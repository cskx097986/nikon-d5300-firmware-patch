/* nefdec: decode a Nikon NEF image strip with a Huffman table chosen on the command line.
 *
 * Usage: nefdec FILE OFFSET BYTES WIDTH HEIGHT TABLE P0 P1 P2 P3 [SPLIT_ROW] [OUT.pgm]
 *   TABLE: 0 = 12-bit lossy, 1 = 12-bit lossy after split, 2 = 12-bit lossless,
 *          3 = 14-bit lossy, 4 = 14-bit lossy after split, 5 = 14-bit lossless
 *   OFFSET, BYTES, WIDTH, HEIGHT and the starting predictors P0..P3 come from nefinfo.py (or use nefcheck.py).
 *
 * It does not read any compression tag. Decoding a strip with every table shows which one the camera used:
 * wrong tables give mostly impossible values. Lossy strips decode to curve indexes, not final pixel values.
 * Reports invalid codes, out-of-range values, bytes consumed and the value range.
 *
 * The Huffman tables and the difference decoding follow dcraw by Dave Coffin; see THIRD_PARTY.md.
 * Because of that, agreement with dcraw is not a fully independent check.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const unsigned char trees[6][32] = {
 {0,1,5,1,1,1,1,1,1,2,0,0,0,0,0,0, 5,4,3,6,2,7,1,0,8,9,11,10,12},
 {0,1,5,1,1,1,1,1,1,2,0,0,0,0,0,0, 0x39,0x5a,0x38,0x27,0x16,5,4,3,2,1,0,11,12,12},
 {0,1,4,2,3,1,2,0,0,0,0,0,0,0,0,0, 5,4,6,3,7,2,8,1,9,0,10,11,12},
 {0,1,4,3,1,1,1,1,1,2,0,0,0,0,0,0, 5,6,4,7,8,3,9,2,1,0,10,11,12,13,14},
 {0,1,5,1,1,1,1,1,1,1,2,0,0,0,0,0, 8,0x5c,0x4b,0x3a,0x29,7,6,5,4,3,2,1,0,13,14},
 {0,1,4,2,2,3,1,2,0,0,0,0,0,0,0,0, 7,6,8,5,9,4,10,3,11,12,2,0,1,13,14}};

static unsigned char *buf; static long blen, bpos; static unsigned long long bitbuf; static int vbits;
static int overrun;
static unsigned getbits(int n) {
  if (n == 0) return 0;
  while (vbits < n) { int c = bpos < blen ? buf[bpos] : 0; if (bpos >= blen) overrun++; bpos++; bitbuf = (bitbuf << 8) | c; vbits += 8; }
  return (unsigned)(bitbuf >> (vbits - n)) & ((1u << n) - 1);
}
static void skipbits(int n) { vbits -= n; }

/* canonical Huffman: decode by walking code lengths */
static int cnt[17], sym[256], nsym;
static void build(const unsigned char *t) { nsym = 0; for (int l = 1; l <= 16; l++) { cnt[l] = t[l-1]; nsym += t[l-1]; } for (int i = 0; i < nsym; i++) sym[i] = t[16+i]; }
static int gethuff(int *bad) {
  int code = 0, first = 0, idx = 0;
  for (int l = 1; l <= 16; l++) {
    code = (code << 1) | (int)getbits(1); skipbits(1);
    if (code - first < cnt[l]) return sym[idx + code - first];
    idx += cnt[l]; first = (first + cnt[l]) << 1;
  }
  (*bad)++; return 0;
}

int main(int argc, char **argv) {
  if (argc < 11) { fprintf(stderr, "usage\n"); return 1; }
  FILE *f = fopen(argv[1], "rb"); long off = atol(argv[2]); blen = atol(argv[3]);
  int w = atoi(argv[4]), h = atoi(argv[5]), tree = atoi(argv[6]);
  int vpred[2][2] = {{atoi(argv[7]), atoi(argv[8])}, {atoi(argv[9]), atoi(argv[10])}};
  int split = argc > 11 ? atoi(argv[11]) : 0; const char *out = argc > 12 ? argv[12] : NULL;
  int bits = tree >= 3 ? 14 : 12, maxv = (1 << bits) - 1;
  buf = malloc(blen); fseek(f, off, SEEK_SET); if (fread(buf, 1, blen, f) != (size_t)blen) return 2; fclose(f);
  unsigned short *img = out ? malloc((size_t)w * h * 2) : NULL;
  build(trees[tree]);
  long bad = 0, outrange = 0; int badrow = -1, minv = 1 << 30, maxseen = -1, hpred[2];
  for (int row = 0; row < h; row++) {
    if (split && row == split) build(trees[tree + 1]);
    int rb = 0;
    for (int col = 0; col < w; col++) {
      int b = 0, i = gethuff(&b), len = i & 15, shl = i >> 4;
      int diff = ((getbits(len - shl) << 1) + 1) << shl >> 1; skipbits(len - shl);
      if (len > 0 && (diff & (1 << (len - 1))) == 0) diff -= (1 << len) - !shl;
      if (len == 0) diff = 0;
      if (col < 2) hpred[col] = vpred[row & 1][col] += diff; else hpred[col & 1] += diff;
      int v = hpred[col & 1];
      if (b) rb++;
      if (v < 0 || v > maxv) outrange++;
      if (v < minv) minv = v; if (v > maxseen) maxseen = v;
      if (img) img[(size_t)row * w + col] = v < 0 ? 0 : v > 65535 ? 65535 : v;
    }
    bad += rb; if (rb && badrow < 0) badrow = row;
  }
  long used = bpos - vbits / 8;
  printf("tree=%d bits=%d invalid_codes=%ld first_bad_row=%d out_of_range=%ld (%.3f%%) min=%d max=%d bytes_used=%ld of %ld (%+ld) overrun=%d\n",
         tree, bits, bad, badrow, outrange, 100.0 * outrange / ((double)w * h), minv, maxseen, used, blen, used - blen, overrun);
  if (img) { FILE *o = fopen(out, "wb"); fprintf(o, "P5\n%d %d\n65535\n", w, h);
    for (size_t k = 0; k < (size_t)w * h; k++) { unsigned short s = img[k]; unsigned char be[2] = {s >> 8, s & 255}; fwrite(be, 1, 2, o); } fclose(o); }
  return 0;
}
