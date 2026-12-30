/* DXT1 / DXT3 / DXT5 block compressor of KF1CMT (loaded by src/kf_dxt.py as assets/kf_dxt.dll).
   Colours: every way to split the 16 pixels, ordered along the block's main axis, over the four colours of the
   palette is tried with its best end points ("cluster fit"), then the rounded end points are nudged.
   Build: src/native/build.bat (MSVC, x64). */
#include <string.h>

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;

static float clampf(float v) { return v < 0.f ? 0.f : v > 255.f ? 255.f : v; }

static void expand(u16 c, int *o)
{
    int r = c >> 11, g = (c >> 5) & 63, b = c & 31;
    o[0] = (r << 3) | (r >> 2);
    o[1] = (g << 2) | (g >> 4);
    o[2] = (b << 3) | (b >> 2);
}

static u16 pack565(const float *c)
{
    int r = (int)(clampf(c[0]) * 31.f / 255.f + .5f), g = (int)(clampf(c[1]) * 63.f / 255.f + .5f), b = (int)(clampf(c[2]) * 31.f / 255.f + .5f);
    return (u16)((r << 11) | (g << 5) | b);
}

/* squared error of a block with these end points; idx: the 2-bit indices */
static int eval(const int px[16][3], u16 a, u16 b, u32 *idx, int stop)
{
    int p[4][3], err = 0, i, j, k;
    u32 bits = 0;
    expand(a, p[0]);
    expand(b, p[1]);
    for (k = 0; k < 3; k++) {
        p[2][k] = (2 * p[0][k] + p[1][k] + 1) / 3;
        p[3][k] = (p[0][k] + 2 * p[1][k] + 1) / 3;
    }
    for (i = 0; i < 16; i++) {
        int best = 0x7fffffff, at = 0;
        for (j = 0; j < 4; j++) {
            int r = px[i][0] - p[j][0], g = px[i][1] - p[j][1], c = px[i][2] - p[j][2], d = r * r + g * g + c * c;
            if (d < best) { best = d; at = j; }
        }
        err += best;
        if (err >= stop) return err;
        bits |= (u32)at << (2 * i);
    }
    *idx = bits;
    return err;
}

static void try_pair(const int px[16][3], u16 a, u16 b, u16 *ba, u16 *bb, u32 *bi, int *be)
{
    u32 idx = 0;
    int e = eval(px, a, b, &idx, *be);
    if (e < *be) { *be = e; *ba = a; *bb = b; *bi = idx; }
}

/* the end points one step up / down in each channel, as long as it helps */
static void nudge(const int px[16][3], u16 *ba, u16 *bb, u32 *bi, int *be)
{
    static const int shift[3] = {11, 5, 0}, top[3] = {31, 63, 31};
    int round, s, k, d, before;
    for (round = 0; round < 8 && *be; round++) {
        before = *be;
        for (k = 0; k < 3; k++)
            for (s = 0; s < 3; s++)               /* first, second, both */
                for (d = -1; d <= 1; d += 2) {
                    int a = (*ba >> shift[k]) & top[k], b = (*bb >> shift[k]) & top[k];
                    int na = s != 1 ? a + d : a, nb = s != 0 ? b + d : b;
                    if (na < 0 || na > top[k] || nb < 0 || nb > top[k]) continue;
                    try_pair(px, (u16)((*ba & ~(top[k] << shift[k])) | (na << shift[k])),
                             (u16)((*bb & ~(top[k] << shift[k])) | (nb << shift[k])), ba, bb, bi, be);
                }
        if (*be == before) break;
    }
}

static void colour_block(const int px[16][3], u8 *out)
{
    float mean[3] = {0, 0, 0}, cov[6] = {0}, axis[3], key[16], sum[17][3], len;
    int order[16], i, j, k, l, be = 0x7fffffff, pass, same = 1;
    u16 ba = 0, bb = 0, c0, c1;
    u32 bi = 0;

    for (i = 0; i < 16; i++) {
        for (k = 0; k < 3; k++) mean[k] += px[i][k] / 16.f;
        if (memcmp(px[i], px[0], sizeof(px[0]))) same = 0;
    }
    {
        u16 m = pack565(mean);
        try_pair(px, m, m, &ba, &bb, &bi, &be);
    }
    if (!same) {
        for (i = 0; i < 16; i++) {
            float r = px[i][0] - mean[0], g = px[i][1] - mean[1], b = px[i][2] - mean[2];
            cov[0] += r * r; cov[1] += r * g; cov[2] += r * b; cov[3] += g * g; cov[4] += g * b; cov[5] += b * b;
        }
        /* the main axis; start from the channel that varies most */
        if (cov[0] >= cov[3] && cov[0] >= cov[5]) { axis[0] = cov[0]; axis[1] = cov[1]; axis[2] = cov[2]; }
        else if (cov[3] >= cov[5]) { axis[0] = cov[1]; axis[1] = cov[3]; axis[2] = cov[4]; }
        else { axis[0] = cov[2]; axis[1] = cov[4]; axis[2] = cov[5]; }
        for (i = 0; i < 12; i++) {
            float x = axis[0] * cov[0] + axis[1] * cov[1] + axis[2] * cov[2];
            float y = axis[0] * cov[1] + axis[1] * cov[3] + axis[2] * cov[4];
            float z = axis[0] * cov[2] + axis[1] * cov[4] + axis[2] * cov[5];
            float ax = x < 0 ? -x : x, ay = y < 0 ? -y : y, az = z < 0 ? -z : z;
            len = ax > ay ? (ax > az ? ax : az) : (ay > az ? ay : az);
            if (len < 1e-6f) break;
            axis[0] = x / len; axis[1] = y / len; axis[2] = z / len;
        }
        for (pass = 0; pass < 3; pass++) {
            float bestf = 1e30f, ea[3] = {0}, eb[3] = {0};
            int before = be;
            for (i = 0; i < 16; i++) {
                float v = px[i][0] * axis[0] + px[i][1] * axis[1] + px[i][2] * axis[2];
                for (j = i; j > 0 && key[j - 1] > v; j--) { key[j] = key[j - 1]; order[j] = order[j - 1]; }
                key[j] = v; order[j] = i;
            }
            sum[0][0] = sum[0][1] = sum[0][2] = 0;
            for (i = 0; i < 16; i++)
                for (k = 0; k < 3; k++) sum[i + 1][k] = sum[i][k] + (px[order[i]][k] - mean[k]);
            /* [0,i) = colour A, [i,j) = 2/3 A, [j,k) = 1/3 A, [k,16) = colour B; least squares for each split */
            for (i = 0; i <= 16; i++)
                for (j = i; j <= 16; j++)
                    for (k = j; k <= 16; k++) {
                        float n1 = (float)(j - i), n2 = (float)(k - j);
                        float aa = i + n1 * (4 / 9.f) + n2 * (1 / 9.f), bb2 = (16 - k) + n2 * (4 / 9.f) + n1 * (1 / 9.f);
                        float ab = (n1 + n2) * (2 / 9.f), det = aa * bb2 - ab * ab, e = 0, a3[3], b3[3];
                        if (det < 1e-4f) continue;
                        det = 1.f / det;
                        for (l = 0; l < 3; l++) {
                            float xa = sum[i][l] + (sum[j][l] - sum[i][l]) * (2 / 3.f) + (sum[k][l] - sum[j][l]) * (1 / 3.f);
                            float xb = sum[16][l] - xa;
                            a3[l] = (xa * bb2 - xb * ab) * det;
                            b3[l] = (xb * aa - xa * ab) * det;
                            e -= a3[l] * xa + b3[l] * xb;      /* (without the constant part) */
                        }
                        if (e < bestf) {
                            bestf = e;
                            for (l = 0; l < 3; l++) { ea[l] = a3[l] + mean[l]; eb[l] = b3[l] + mean[l]; }
                        }
                    }
            if (bestf < 1e29f) try_pair(px, pack565(ea), pack565(eb), &ba, &bb, &bi, &be);
            /* once more along the line between the end points that were found */
            for (l = 0, len = 0; l < 3; l++) { axis[l] = eb[l] - ea[l]; len += axis[l] * axis[l]; }
            if (len < 1e-3f || (pass && be >= before)) break;
        }
        {   /* the darkest and the brightest pixel as they are: what a block of two flat colours needs */
            float lo[3], hi[3];
            for (k = 0; k < 3; k++) { lo[k] = (float)px[order[0]][k]; hi[k] = (float)px[order[15]][k]; }
            try_pair(px, pack565(lo), pack565(hi), &ba, &bb, &bi, &be);
        }
    }
    nudge(px, &ba, &bb, &bi, &be);
    c0 = ba; c1 = bb;
    if (c0 < c1) { c0 = bb; c1 = ba; bi ^= 0x55555555u; }      /* four colours need colour 0 > colour 1 */
    else if (c0 == c1) bi = 0;
    out[0] = (u8)c0; out[1] = (u8)(c0 >> 8); out[2] = (u8)c1; out[3] = (u8)(c1 >> 8);
    for (i = 0; i < 4; i++) out[4 + i] = (u8)(bi >> (8 * i));
}

/* a0 > a1: eight values between them; else six and 0, 255 */
static int alpha_eval(const u8 *a, int a0, int a1, u8 *idx, int stop)
{
    int p[8], i, j, err = 0;
    p[0] = a0; p[1] = a1;
    if (a0 > a1) for (i = 1; i < 7; i++) p[i + 1] = ((7 - i) * a0 + i * a1 + 3) / 7;
    else { for (i = 1; i < 5; i++) p[i + 1] = ((5 - i) * a0 + i * a1 + 2) / 5; p[6] = 0; p[7] = 255; }
    for (i = 0; i < 16; i++) {
        int best = 0x7fffffff, at = 0;
        for (j = 0; j < 8; j++) { int d = a[i] - p[j]; d *= d; if (d < best) { best = d; at = j; } }
        err += best;
        if (err >= stop) return err;
        idx[i] = (u8)at;
    }
    return err;
}

static void alpha_block(const u8 *a, u8 *out)
{
    int lo = 255, hi = 0, l6 = 256, h6 = -1, i, m, be = 0x7fffffff, b0 = 0, b1 = 0;
    u8 idx[16], bi[16] = {0};
    unsigned long long bits = 0;
    for (i = 0; i < 16; i++) {
        if (a[i] < lo) lo = a[i];
        if (a[i] > hi) hi = a[i];
        if (a[i] > 0 && a[i] < 255) { if (a[i] < l6) l6 = a[i]; if (a[i] > h6) h6 = a[i]; }
    }
    if (h6 < 0) { l6 = lo; h6 = lo; }
    for (m = 0; m < 2; m++) {
        int s0 = m ? l6 : hi, s1 = m ? h6 : lo, d0, d1, c0 = s0, c1 = s1, moved = 1, round;
        for (round = 0; round < 8 && moved && be; round++) {
            moved = 0;
            s0 = c0; s1 = c1;
            for (d0 = -2; d0 <= 2; d0++)
                for (d1 = -2; d1 <= 2; d1++) {
                    int x = s0 + d0, y = s1 + d1, e;
                    if (x < 0 || y < 0 || x > 255 || y > 255 || (m ? x > y : x <= y)) continue;
                    e = alpha_eval(a, x, y, idx, be);
                    if (e < be) { be = e; b0 = x; b1 = y; memcpy(bi, idx, 16); c0 = x; c1 = y; moved = 1; }
                }
        }
    }
    out[0] = (u8)b0; out[1] = (u8)b1;
    for (i = 0; i < 16; i++) bits |= (unsigned long long)bi[i] << (3 * i);
    for (i = 0; i < 6; i++) out[2 + i] = (u8)(bits >> (8 * i));
}

/* rgba: w * h * 4 bytes; fmt 1 / 3 / 5; the block rows [from, to). Sides that are no multiple of 4 repeat their last pixel. */
__declspec(dllexport) int kf_dxt(const u8 *rgba, int w, int h, int fmt, int from, int to, u8 *out)
{
    int bw = (w + 3) / 4, x, y, i, size = fmt == 1 ? 8 : 16;
    for (y = from; y < to; y++)
        for (x = 0; x < bw; x++) {
            int px[16][3];
            u8 a[16], *o = out + (size_t)(y * bw + x) * size;
            for (i = 0; i < 16; i++) {
                int sx = x * 4 + (i & 3), sy = y * 4 + (i >> 2);
                const u8 *p = rgba + ((size_t)(sy < h ? sy : h - 1) * w + (sx < w ? sx : w - 1)) * 4;
                px[i][0] = p[0]; px[i][1] = p[1]; px[i][2] = p[2]; a[i] = p[3];
            }
            if (fmt == 3) {
                for (i = 0; i < 8; i++) o[i] = (u8)(((a[2 * i] * 15 + 127) / 255) | (((a[2 * i + 1] * 15 + 127) / 255) << 4));
                o += 8;
            } else if (fmt == 5) { alpha_block(a, o); o += 8; }
            colour_block((const int (*)[3])px, o);
        }
    return 1;
}
