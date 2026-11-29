/*
 * A baseline JPEG decoder for the D5300 research machine: Huffman coding, 8 bits, one interleaved scan, 1 or 3 components.
 * The result is 4:2:2, two bytes a pixel, as the firmware sizes its buffers.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
typedef struct Jpeg {
    const uint8_t *in, *end;
    uint32_t bits;
    int count;
    int width, height, restart, n;
    uint16_t quant[4][64];
    struct { uint8_t size[65536], value[65536]; } *huff[2][4];   /* looked up by the next 16 bits */
    struct { int id, h, v, q, dc, ac, pred, stride; uint8_t *plane; } c[3];
    int hmax, vmax, mcux, mcuy;
} Jpeg;

static const uint8_t jpeg_zigzag[64] = {
    0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63
};

static unsigned jpeg_peek(Jpeg *j, int n)
{
    while (j->count < n) {
        unsigned byte = 0;                       /* at a marker or the end: zeros */

        if (j->in < j->end) {
            if (*j->in != 0xFF) {
                byte = *j->in++;
            } else if (j->in + 1 < j->end && j->in[1] == 0) {
                byte = 0xFF;
                j->in += 2;
            }
        }
        j->bits = j->bits << 8 | byte;
        j->count += 8;
    }
    return j->bits >> (j->count - n) & ((1u << n) - 1);
}

static int jpeg_symbol(Jpeg *j, int class, int table)
{
    unsigned next = jpeg_peek(j, 16);
    int size = j->huff[class][table]->size[next];

    if (!size) {
        return -1;
    }
    j->count -= size;
    return j->huff[class][table]->value[next];
}

static int jpeg_extend(Jpeg *j, int n)
{
    int v;

    if (!n) {
        return 0;
    }
    v = jpeg_peek(j, n);
    j->count -= n;
    return v < 1 << (n - 1) ? v - (1 << n) + 1 : v;
}

static void jpeg_idct(const int *in, uint8_t *out, int stride)
{
    static float cosine[8][8];
    float t[64];

    if (cosine[0][0] == 0) {
        for (int x = 0; x < 8; x++) {
            for (int u = 0; u < 8; u++) {
                cosine[x][u] = cosf((2 * x + 1) * u * (float)G_PI / 16) * (u ? 0.5f : 0.35355339f);
            }
        }
    }
    for (int v = 0; v < 8; v++) {
        for (int x = 0; x < 8; x++) {
            float sum = 0;

            for (int u = 0; u < 8; u++) {
                sum += in[8 * v + u] ? in[8 * v + u] * cosine[x][u] : 0;
            }
            t[8 * v + x] = sum;
        }
    }
    for (int y = 0; y < 8; y++) {
        for (int x = 0; x < 8; x++) {
            float sum = 128.5f;

            for (int v = 0; v < 8; v++) {
                sum += t[8 * v + x] * cosine[y][v];
            }
            out[y * stride + x] = sum < 0 ? 0 : sum > 255 ? 255 : (uint8_t)sum;
        }
    }
}

static bool jpeg_block(Jpeg *j, int i, uint8_t *out)
{
    int coef[64] = { 0 };
    int size = jpeg_symbol(j, 0, j->c[i].dc);

    if (size < 0 || size > 15) {
        return false;
    }
    j->c[i].pred += jpeg_extend(j, size);
    coef[0] = j->c[i].pred * j->quant[j->c[i].q][0];
    for (int k = 1; k < 64; k++) {
        int rs = jpeg_symbol(j, 1, j->c[i].ac);

        if (rs < 0) {
            return false;
        }
        if (rs == 0) {
            break;
        }
        k += rs >> 4;
        if (k > 63) {
            return false;
        }
        coef[jpeg_zigzag[k]] = jpeg_extend(j, rs & 15) * j->quant[j->c[i].q][k];
    }
    jpeg_idct(coef, out, j->c[i].stride);
    return true;
}

static bool jpeg_scan(Jpeg *j)
{
    for (int i = 0; i < j->n; i++) {
        if (!j->huff[0][j->c[i].dc] || !j->huff[1][j->c[i].ac]) {
            return false;
        }
        j->c[i].stride = 8 * j->c[i].h * j->mcux;
        j->c[i].plane = g_malloc0(j->c[i].stride * 8 * j->c[i].v * j->mcuy);
    }
    for (int m = 0; m < j->mcux * j->mcuy; m++) {
        if (j->restart && m && m % j->restart == 0) {
            j->count = 0;
            while (j->in + 1 < j->end && !(j->in[0] == 0xFF && (j->in[1] & 0xF8) == 0xD0)) {
                j->in++;
            }
            j->in += 2;
            for (int i = 0; i < j->n; i++) {
                j->c[i].pred = 0;
            }
        }
        for (int i = 0; i < j->n; i++) {
            for (int b = 0; b < j->c[i].h * j->c[i].v; b++) {
                int x = 8 * (m % j->mcux * j->c[i].h + b % j->c[i].h), y = 8 * (m / j->mcux * j->c[i].v + b / j->c[i].h);

                if (!jpeg_block(j, i, j->c[i].plane + y * j->c[i].stride + x)) {
                    return false;
                }
            }
        }
    }
    return true;
}

static bool jpeg_huffman(Jpeg *j, const uint8_t *p, const uint8_t *end)
{
    while (p + 17 <= end) {
        int class = p[0] >> 4, table = p[0] & 15;
        unsigned code = 0;
        const uint8_t *value = p + 17;

        if (class > 1 || table > 3) {
            return false;
        }
        if (!j->huff[class][table]) {
            j->huff[class][table] = g_malloc(sizeof(*j->huff[0][0]));
        }
        memset(j->huff[class][table], 0, sizeof(*j->huff[0][0]));
        for (int size = 1; size <= 16; size++) {
            for (int i = 0; i < p[size]; i++, code += 1 << (16 - size)) {
                if (value >= end || code + (1 << (16 - size)) > 65536) {
                    return false;
                }
                memset(j->huff[class][table]->size + code, size, 1 << (16 - size));
                memset(j->huff[class][table]->value + code, *value++, 1 << (16 - size));
            }
        }
        p = value;
    }
    return true;
}

/* true: the planes are filled. The caller frees them with jpeg_free either way. */
static bool jpeg_decode(Jpeg *j, const uint8_t *data, size_t size)
{
    const uint8_t *p = data, *end = data + size;

    memset(j, 0, sizeof(*j));
    if (size < 4 || p[0] != 0xFF || p[1] != 0xD8) {
        return false;
    }
    p += 2;
    while (p + 4 <= end) {
        int marker = p[1], length = p[2] << 8 | p[3];
        const uint8_t *s = p + 4, *next = p + 2 + length;

        if (p[0] != 0xFF) {
            return false;
        }
        if (marker == 0xFF) {
            p++;
            continue;
        }
        if (length < 2 || next > end) {
            return false;
        }
        if (marker == 0xDB) {
            while (s + 65 <= next) {
                int wide = s[0] >> 4, id = s[0] & 3;

                if (wide > 1 || s + 1 + 64 * (1 + wide) > next) {
                    return false;
                }
                for (int i = 0; i < 64; i++) {
                    j->quant[id][i] = wide ? s[1 + 2 * i] << 8 | s[2 + 2 * i] : s[1 + i];
                }
                s += 1 + 64 * (1 + wide);
            }
        } else if (marker == 0xC4) {
            if (!jpeg_huffman(j, s, next)) {
                return false;
            }
        } else if (marker == 0xC0 || marker == 0xC1) {
            if (length < 11 || s[0] != 8) {
                return false;
            }
            j->height = s[1] << 8 | s[2];
            j->width = s[3] << 8 | s[4];
            j->n = s[5];
            if ((j->n != 1 && j->n != 3) || length < 8 + 3 * j->n || !j->width || !j->height) {
                return false;
            }
            j->hmax = j->vmax = 1;
            for (int i = 0; i < j->n; i++) {
                j->c[i].id = s[6 + 3 * i];
                j->c[i].h = j->n == 1 ? 1 : s[7 + 3 * i] >> 4;
                j->c[i].v = j->n == 1 ? 1 : s[7 + 3 * i] & 15;
                j->c[i].q = s[8 + 3 * i] & 3;
                if (j->c[i].h < 1 || j->c[i].h > 2 || j->c[i].v < 1 || j->c[i].v > 2) {
                    return false;
                }
                j->hmax = MAX(j->hmax, j->c[i].h);
                j->vmax = MAX(j->vmax, j->c[i].v);
            }
            j->mcux = DIV_ROUND_UP(j->width, 8 * j->hmax);
            j->mcuy = DIV_ROUND_UP(j->height, 8 * j->vmax);
        } else if (marker >= 0xC2 && marker <= 0xCF && marker != 0xC8 && marker != 0xCC) {
            return false;                        /* progressive, lossless or arithmetic */
        } else if (marker == 0xDD) {
            j->restart = s[0] << 8 | s[1];
        } else if (marker == 0xDA) {
            if (!j->n || s[0] != j->n || length < 6 + 2 * j->n) {
                return false;
            }
            for (int i = 0; i < j->n; i++) {
                for (int k = 0; k < j->n; k++) {
                    if (j->c[k].id == s[1 + 2 * i]) {
                        j->c[k].dc = s[2 + 2 * i] >> 4 & 3;
                        j->c[k].ac = s[2 + 2 * i] & 3;
                    }
                }
            }
            j->in = next;
            j->end = end;
            return jpeg_scan(j);
        }
        p = next;
    }
    return false;
}

static void jpeg_free(Jpeg *j)
{
    for (int i = 0; i < 8; i++) {
        g_free(j->huff[i / 4][i % 4]);
    }
    for (int i = 0; i < 3; i++) {
        g_free(j->c[i].plane);
    }
}

/* one line of 4:2:2, Y Cb Y Cr; width is even */
static void jpeg_line(Jpeg *j, int y, int width, uint8_t *out)
{
    for (int x = 0; x < width; x += 2) {
        int v[4];

        for (int k = 0; k < 4; k++) {                /* Y0 Y1 Cb Cr */
            int i = k < 2 ? 0 : k - 1;

            if (i >= j->n) {
                v[k] = 128;
                continue;
            }
            int line = y * j->c[i].v / j->vmax;
            int at = (x + (k == 1)) * j->c[i].h / j->hmax;
            const uint8_t *row = j->c[i].plane + line * j->c[i].stride;

            v[k] = k >= 2 && j->c[i].h == j->hmax && at + 1 < j->c[i].stride ? (row[at] + row[at + 1] + 1) / 2 : row[at];
        }
        out[2 * x] = v[0];
        out[2 * x + 1] = v[2];
        out[2 * x + 2] = v[1];
        out[2 * x + 3] = v[3];
    }
}

/*
 * The encoder: 4:2:2 to a whole file with SOI, DQT, SOF0, DHT, SOS and EOI. The firmware has no code that makes these markers, and the pictures inside a
 * camera's NEF have just them (photo). Tables come as register words: quantisers in rows of eight, Huffman tables as in a DHT segment.
 */
typedef struct {
    GByteArray *out;
    uint32_t bits;
    int count;
    struct { uint16_t code[256]; uint8_t size[256]; } huff[2][2];   /* class, table */
} JpegOut;

static void jpeg_put(JpegOut *o, uint32_t v, int n)
{
    while (n--) {
        o->bits = o->bits << 1 | (v >> n & 1);
        if (++o->count == 8) {
            uint8_t b[2] = { o->bits, 0 };

            g_byte_array_append(o->out, b, b[0] == 0xFF ? 2 : 1);
            o->bits = o->count = 0;
        }
    }
}

static void jpeg_code(JpegOut *o, int class, int table, int symbol)
{
    jpeg_put(o, o->huff[class][table].code[symbol], o->huff[class][table].size[symbol]);
}

static void jpeg_value(JpegOut *o, int v, int size)
{
    jpeg_put(o, v < 0 ? v - 1 : v, size);
}

static void jpeg_encode_block(JpegOut *o, const float *in, const uint32_t *quant, int table, int *pred)
{
    static float cosine[8][8];
    float a[64], b[64];
    int q[64], run = 0, d;

    if (!cosine[0][0]) {
        for (int u = 0; u < 8; u++) {
            for (int x = 0; x < 8; x++) {
                cosine[u][x] = cosf((2 * x + 1) * u * M_PI / 16) * (u ? 0.5f : 0.35355339f);
            }
        }
    }
    for (int y = 0; y < 8; y++) {
        for (int u = 0; u < 8; u++) {
            a[8 * y + u] = 0;
            for (int x = 0; x < 8; x++) {
                a[8 * y + u] += in[8 * y + x] * cosine[u][x];
            }
        }
    }
    for (int u = 0; u < 8; u++) {
        for (int v = 0; v < 8; v++) {
            b[8 * v + u] = 0;
            for (int y = 0; y < 8; y++) {
                b[8 * v + u] += a[8 * y + u] * cosine[v][y];
            }
        }
    }
    for (int i = 0; i < 64; i++) {
        q[i] = lrintf(b[jpeg_zigzag[i]] / MAX(quant[jpeg_zigzag[i]], 1));
    }
    d = q[0] - *pred;
    *pred = q[0];
    jpeg_code(o, 0, table, 32 - clz32(ABS(d)));
    jpeg_value(o, d, 32 - clz32(ABS(d)));
    for (int i = 1; i < 64; i++) {
        int size = 32 - clz32(ABS(q[i]));

        if (!q[i]) {
            run++;
            continue;
        }
        for (; run > 15; run -= 16) {
            jpeg_code(o, 1, table, 0xF0);
        }
        jpeg_code(o, 1, table, run << 4 | size);
        jpeg_value(o, q[i], size);
        run = 0;
    }
    if (run) {
        jpeg_code(o, 1, table, 0);
    }
}

/* lines(opaque, y) gives line y of a picture whose sides are multiples of 16 and 8 */
static GByteArray *jpeg_encode(const uint32_t *quant, const uint32_t *huff, int width, int height, int mcux, int mcuy,
                               const uint8_t *(*lines)(void *opaque, int y), void *opaque)
{
    static const uint8_t soi[] = { 0xFF, 0xD8, 0xFF, 0xDB, 0, 132 }, sos[] = { 0xFF, 0xDA, 0, 12, 3, 1, 0, 2, 0x11, 3, 0x11, 0, 63, 0 };
    static const uint8_t eoi[] = { 0xFF, 0xD9 };
    const uint8_t sof[] = { 0xFF, 0xC0, 0, 17, 8, height >> 8, height, width >> 8, width, 3, 1, 0x21, 0, 2, 0x11, 1, 3, 0x11, 1 };
    JpegOut o = { .out = g_byte_array_new() };
    int pred[3] = { 0 };
    g_autofree float *part = g_new(float, 4 * 64 * mcux);

    g_byte_array_append(o.out, soi, sizeof(soi));
    for (uint8_t t = 0; t < 2; t++) {
        g_byte_array_append(o.out, &t, 1);
        for (int i = 0; i < 64; i++) {
            uint8_t b = quant[64 * t + jpeg_zigzag[i]];

            g_byte_array_append(o.out, &b, 1);
        }
    }
    g_byte_array_append(o.out, sof, sizeof(sof));
    g_byte_array_append(o.out, (const uint8_t[]) { 0xFF, 0xC4, 1, 0xA2 }, 4);
    for (int t = 0; t < 2; t++) {
        for (int class = 0; class < 2; class++) {
            const uint32_t *p = huff + (0x400 * t + 0x80 * class) / 4;
            uint8_t b = class << 4 | t;
            unsigned code = 0, n = 0;

            g_byte_array_append(o.out, &b, 1);
            for (int i = 0; i < 16; i++) {
                for (int k = 0; k < (p[i] & 0xFF) && n < 162; k++) {
                    uint8_t symbol = p[16 + n++];

                    o.huff[class][t].code[symbol] = code++;
                    o.huff[class][t].size[symbol] = i + 1;
                }
                code <<= 1;
            }
            for (int i = 0; i < 16 + (class ? 162 : 12); i++) {
                b = p[i];
                g_byte_array_append(o.out, &b, 1);
            }
        }
    }
    g_byte_array_append(o.out, sos, sizeof(sos));
    for (int my = 0; my < mcuy; my++) {
        for (int y = 0; y < 8; y++) {
            const uint8_t *p = lines(opaque, 8 * my + y);

            for (int mx = 0; mx < mcux; mx++) {
                for (int x = 0; x < 16; x++) {
                    part[256 * mx + 64 * (x / 8) + 8 * y + x % 8] = p[32 * mx + 2 * x] - 128;
                }
                for (int x = 0; x < 8; x++) {
                    part[256 * mx + 128 + 8 * y + x] = p[32 * mx + 4 * x + 1] - 128;
                    part[256 * mx + 192 + 8 * y + x] = p[32 * mx + 4 * x + 3] - 128;
                }
            }
        }
        for (int mx = 0; mx < mcux; mx++) {
            jpeg_encode_block(&o, part + 256 * mx, quant, 0, &pred[0]);
            jpeg_encode_block(&o, part + 256 * mx + 64, quant, 0, &pred[0]);
            jpeg_encode_block(&o, part + 256 * mx + 128, quant + 64, 1, &pred[1]);
            jpeg_encode_block(&o, part + 256 * mx + 192, quant + 64, 1, &pred[2]);
        }
    }
    jpeg_put(&o, 0x7F, o.count ? 8 - o.count : 0);
    g_byte_array_append(o.out, eoi, sizeof(eoi));
    return o.out;
}
