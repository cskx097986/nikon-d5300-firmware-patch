/*
 * Capture: the sensor's front end, included by d5300.c.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Block 0's part is made from the code of the still task (0x901F1E6A, task SENSSENS) and the log that this task keeps, read from a camera after one photo of
 * 1/80 s (docs/emulation.md). Port 0xD pin 4 (start) rises as message 1A is sent. Port 0xD pin 3, high at rest, answers port 0x12 pin 4: it falls,
 * rises, falls at the end of the exposure and, after a short high pulse and the readout, falls once more. Pin 4 falls when the firmware takes the sensor's
 * power away (port 0x12 pin 3). What the pin means to block 0 is not known; the pauses are those of the log.
 * Timing generator 0xA0000000: +0x58 bit 0 starts a frame, with bit 4 a reset of the sensor, after which nothing is reported (inferred: the camera's log has
 * one readout a photo), +0x60 bits 16-: the time of a line (inferred: 0x4AC at 14 bits below ISO 6400, 0x37C else, 0x477 for other values of message 1A's
 * last byte). Front end 0xA0080000: +4 enabled outputs, +0x20 interrupt mask, +0x2C status (GIC 56): bit 22 the readout starts, bit 0 it is over,
 * bit 1 the frame writer, bit 2 the writer of the reduced copy. Frame writer 0xA0081000: +0 start (3), +8 bytes written, +0xC address, +0x18 bits, +0x1C
 * height, +0x20 width, +0x40 black.
 */
#define SENSOR_BASE  0xA0000000
#define FRONT_BASE   0xA0080000
#define FRONT_SIZE   0x10000
#define FRONT_IRQ    56
#define SYNC_US      300                 /* invented, with the code's 0.4 ms before it less than the log's 1 ms */
#define FRAME_US     203000              /* camera's log: V44 to D46 */
#define ANSWER_US    1000                /* camera's log */
#define OPEN_US      33000               /* the same: from the answer to the pin's rise */
#define CLOSE_US     6500                /* the same: 19 ms less an exposure of 12.5 */
#define LAST_US      45000               /* the same: 55 ms after the readout, of which the code waits 10 */
#define PULSE_US     10000               /* shorter: the pulse of 0.41 ms before the readout */
#define EXPOSURE_MAX 2000000             /* longer ones are cut short */

static void front_log(D5300State *s, uint32_t addr, uint32_t value)
{
    if (s->log) {
        fprintf(s->log, "W %08x %08x pc %08x\n", addr, value, current_pc());
    }
}

static void front_update(FrontEnd *u)
{
    qemu_set_irq(u->s->irq[FRONT_IRQ], (u->reg[0x2C / 4] & u->reg[0x20 / 4]) != 0);
    qemu_set_irq(u->s->irq[FRONT_IRQ + 1], (u->reg[0x4C / 4] & u->reg[0x40 / 4]) != 0);
}

static uint64_t front_sum(FrontEnd *u)
{
    uint64_t sum = 0xCBF29CE484222325;
    const uint64_t *p = memory_region_get_ram_ptr(MACHINE(u->s)->ram) + (u->frame - RAM_BASE);

    for (int i = 0; i < u->frame_size / 8; i++) {
        sum = (sum ^ p[i]) * 0x100000001B3;
    }
    return sum;
}

/*
 * What the front end does to a pixel is a hypothesis: not code, but the registers' values and what photos show (docs/emulation.md).
 * Signal above black, as the file of sensor= has it (16-bit words around 600; without a file a pattern), times the gain of its place in the 2 x 2 pattern
 * (+0x1C9C: R, G, B, G, inferred from the values; 0x1000 is 1), times +0x1CAC (the same order) and +0x1CBC (0x80 is 1), rounded; not below four times
 * +0x1CC4 (13 bits signed); plus the writer's black, which is 600 for 12 bits too. Not modelled: the curves +0x1B88, +0x1810 and +0x189C, the list of pixels, the enable word.
 */
static int front_pixel(FrontEnd *u, int v, int x, int y, uint32_t black, unsigned bits)
{
    static const uint8_t place[2][2] = { { 0, 1 }, { 3, 2 } };
    int c = place[y & 1][x & 1];
    double g = u->reg[0x1C9C / 4 + c] / 4096.0 * u->reg[0x1CAC / 4 + c] / 4096.0 * u->reg[0x1CBC / 4] / 128.0;
    int floor_ = 4 * sextract32(u->reg[0x1CC4 / 4], 0, 13);

    v = MAX(lrint((v - 600) * g), floor_) + black;
    v = CLAMP(v, 0, 0x3FFF);
    return bits == 12 ? v >> 2 : v;                              /* how 14 bits become 12 is not known */
}

static void put_pixels(uint8_t *line, const uint16_t *v, int width, unsigned bits)
{
    for (int x = 0; x < width; x++) {
        if (bits == 14) {
            stw_le_p(line + 2 * x, v[x]);
        } else if (x & 1) {                                      /* 12 bits packed, the order of 0x902896FC */
            line[3 * x / 2] = (line[3 * x / 2] & 0xF) | v[x] << 4;
            line[3 * x / 2 + 1] = v[x] >> 4;
        } else {
            line[3 * x / 2] = v[x];
            line[3 * x / 2 + 1] = v[x] >> 8;
        }
    }
}

static int get_pixel(const uint8_t *line, int x, unsigned bits)
{
    return bits == 14 ? lduw_le_p(line + 2 * x) & 0x3FFF : (lduw_le_p(line + 3 * x / 2) >> 4 * (x & 1)) & 0xFFF;
}

static void front_frame(FrontEnd *u)
{
    uint32_t *w = u->reg + 0x1000 / 4, to = w[0xC / 4], height = w[0x1C / 4], width = w[0x20 / 4], bits = w[0x18 / 4];
    uint32_t stride = bits == 14 ? (width * 2 + 15) & ~15 : (width * 3 / 2 + 15) & ~15;
    g_autofree uint16_t *line = NULL;
    g_autofree uint8_t *out = NULL;
    FILE *f;

    if (u->s->log) {
        fprintf(u->s->log, "FRAME to %08x, %u x %u, %u bits, black %u\n", to, width, height, bits, w[0x40 / 4]);
    }
    if (to < RAM_BASE || !width || width > 8192 || !height || height > 8192 || to + (uint64_t)stride * height > RAM_BASE + (uint64_t)RAM_SIZE) {
        error_report("d5300: the frame writer's registers make no sense");
        return;
    }
    if (u->s->log) {
        fprintf(u->s->log, "GAIN %x %x %x %x, by ISO %x %x %x %x, push %x, floor %x, enabled %x\n", u->reg[0x1C9C / 4], u->reg[0x1CA0 / 4], u->reg[0x1CA4 / 4],
                u->reg[0x1CA8 / 4], u->reg[0x1CAC / 4], u->reg[0x1CB0 / 4], u->reg[0x1CB4 / 4], u->reg[0x1CB8 / 4], u->reg[0x1CBC / 4], u->reg[0x1CC4 / 4],
                u->reg[0x1800 / 4]);
    }
    line = g_malloc0(2 * width + 16);
    out = g_malloc0(stride + 16);
    f = u->s->sensor ? fopen(u->s->sensor, "rb") : NULL;
    for (int y = 0; y < height; y++) {
        if (!f || fread(line, 2, width, f) != width) {
            for (int x = 0; x < width; x++) {
                line[x] = 600 + ((x ^ y) & 0xFF) * 8;
            }
        }
        for (int x = 0; x < width; x++) {
            line[x] = front_pixel(u, line[x], x, y, w[0x40 / 4], bits);
        }
        put_pixels(out, line, width, bits);
        address_space_write(&address_space_memory, to + y * stride, MEMTXATTRS_UNSPECIFIED, out, stride);
    }
    if (f) {
        fclose(f);
    }
    u->frame = to;
    u->frame_size = height * stride;
    u->frame_sum = front_sum(u);
}

static void front_sync(void *opaque)
{
    FrontEnd *u = opaque;
    uint32_t line = u->timing[0x60 / 4] >> 16;                   /* 0x4AC in the photo of the log */

    timer_mod(u->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + FRAME_US * (int64_t)SCALE_US * (line ? line : 0x4AC) / 0x4AC);
    u->reg[0x2C / 4] |= 0x400000;
    front_update(u);
    if (u->reg[0x1000 / 4] == 3 && u->reg[4 / 4] & 2) {
        front_frame(u);                                          /* all at once, at the beginning */
    }
}

static void front_done(void *opaque)
{
    FrontEnd *u = opaque;
    uint32_t done = 1;

    if (u->reg[0x1000 / 4] == 3 && u->reg[4 / 4] & 2) {
        u->reg[0x1008 / 4] = u->frame_size;
        u->reg[0x1000 / 4] = 0;
        done |= 2 | (u->reg[4 / 4] & 4);
    }
    u->reg[0x2C / 4] |= done;
    front_update(u);
}

static uint64_t front_read(void *opaque, hwaddr off, unsigned size)
{
    FrontEnd *u = opaque;
    uint32_t v = u->reg[off / 4];

    if (off == 0x30) {
        v |= 0x200;                                              /* a set of registers is taken over (0x90030E9C) */
    }
    if (off == 0x8044) {
        v = 0;                                                   /* the pixel list's reader has stopped (0x901F0290) */
    }
    return size == 4 ? v : extract32(v, (off & 3) * 8, size * 8);
}

static void front_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    FrontEnd *u = opaque;
    uint32_t *r = &u->reg[off / 4], was = *r;

    front_log(u->s, FRONT_BASE + off, value);
    if (size != 4) {
        value = deposit32(was, (off & 3) * 8, size * 8, value);
    }
    *r = off == 0x2C || off == 0x4C ? was & ~value : value;
    front_update(u);
}

static const MemoryRegionOps front_ops = {
    .read = front_read,
    .write = front_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
};

static uint64_t timing_read(void *opaque, hwaddr off, unsigned size)
{
    return ((FrontEnd *)opaque)->timing[off / 4];
}

static void timing_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    FrontEnd *u = opaque;
    uint32_t was = u->timing[off / 4];

    front_log(u->s, SENSOR_BASE + off, value);
    u->timing[off / 4] = value;
    if (off == 0x58 && value & ~was & 1 && !(value & 0x10)) {
        timer_mod(u->sync, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + SYNC_US * (int64_t)SCALE_US);
    }
}

static const MemoryRegionOps timing_ops = {
    .read = timing_read,
    .write = timing_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void release_log(FrontEnd *u, const char *what, int level)
{
    if (u->s->log) {
        fprintf(u->s->log, "RELEASE %s %d at %" PRId64 " us\n", what, level, qemu_clock_get_us(QEMU_CLOCK_VIRTUAL));
    }
}

/* byte 2 of message 1A: shutter speed, 1 s is 0, six a stop (12 is 1/4 s: code 0x90267EAE, photo); byte 0 bit 7: a dark frame follows */
static void release_message(D5300State *s, uint8_t cmd, const uint8_t *data)
{
    FrontEnd *u = &s->front;

    if (cmd != 0x1A || u->line) {
        return;
    }
    u->exposure = MAX(1000, MIN(EXPOSURE_MAX, 1e6 * pow(2, (int8_t)data[2] / -6.0)));
    u->frames = data[0] & 0x80 ? 2 : 1;
    u->state = REST;
    u->line = true;
    release_log(u, "start line", 1);
    qemu_irq_raise(qdev_get_gpio_in(s->port[0xD], 4));
}

static void release_answer(void *opaque)
{
    FrontEnd *u = opaque;

    release_log(u, "answer", u->level);
    qemu_set_irq(qdev_get_gpio_in(u->s->port[0xD], 3), u->level);
    if (!u->level && u->state == REST) {                         /* the last step: the pin goes back to rest */
        u->level = 1;
        timer_mod(u->answer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + ANSWER_US * (int64_t)SCALE_US);
    }
}

static void release_set(FrontEnd *u, ReleaseState state, int level, int64_t us)
{
    u->state = state;
    u->level = level;
    timer_mod(u->answer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + us * SCALE_US);
}

/* the firmware moved port 0x12 pin 4 */
static void release_step(FrontEnd *u, int level)
{
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

    if (!u->line) {                                              /* at start-up */
        return;
    }
    switch (u->state) {
    case REST:
        if (!level && u->frames) {                               /* without frames the power is about to go: no answer */
            qemu_irq_raise(qdev_get_gpio_in(u->s->port[0xD], 3));        /* it may still be low from the frame before */
            release_set(u, READY, 0, ANSWER_US);
        }
        break;
    case READY:
        if (level) {
            u->rose = now;
            release_set(u, OPEN, 1, OPEN_US);
        }
        break;
    case OPEN:
        if (!level && now - u->rose < PULSE_US * (int64_t)SCALE_US) {
            release_set(u, READOUT, 1, ANSWER_US);               /* a frame without an exposure (0x901F1B84) */
        } else if (!level) {
            u->frames--;
            release_set(u, CLOSED, 0, u->exposure + CLOSE_US);
        }
        break;
    case CLOSED:                                                 /* the pulse before the readout */
        release_set(u, level ? CLOSED : READOUT, 1, ANSWER_US);
        break;
    case READOUT:
        if (level) {
            release_set(u, REST, 0, LAST_US);
        }
        break;
    }
}

static void release_line(void *opaque, int n, int level)
{
    FrontEnd *u = opaque;

    release_log(u, n == 4 ? "ready" : "power", level);
    if (n == 3 && !level) {
        u->line = false;
        qemu_irq_lower(qdev_get_gpio_in(u->s->port[0xD], 4));
    } else if (n == 4) {
        release_step(u, level);
    }
}

static void add_capture(D5300State *s)
{
    FrontEnd *u = &s->front;

    u->s = s;
    u->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, front_done, u);
    u->sync = timer_new_ns(QEMU_CLOCK_VIRTUAL, front_sync, u);
    u->answer = timer_new_ns(QEMU_CLOCK_VIRTUAL, release_answer, u);
    qdev_connect_gpio_out(s->port[0x12], 3, qemu_allocate_irq(release_line, u, 3));
    qdev_connect_gpio_out(s->port[0x12], 4, qemu_allocate_irq(release_line, u, 4));
    memory_region_init_io(&u->mr, OBJECT(s), &front_ops, u, "d5300.front", FRONT_SIZE);
    memory_region_add_subregion(get_system_memory(), FRONT_BASE, &u->mr);
    memory_region_init_io(&u->timing_mr, OBJECT(s), &timing_ops, u, "d5300.timing", 0x1000);
    memory_region_add_subregion(get_system_memory(), SENSOR_BASE, &u->timing_mr);
}

/* units whose work is not modelled: a job is reported as done. Status registers clear the bits written */
static const struct { uint32_t start, mask, value, status, bits; int irq; } stubs[NUM_STUB] = {
    { 0xA0500000, 0x00000002, 2, 0xA050302C, 1, 77 },            /* face detection (0x900313E4, 0x9003121C) */
    { 0xA0700040, 0x00000001, 1, 0xA070302C, 1, 86 },            /* a copy from memory to memory (M2mDriver.cpp, 0x9033BEA4): made in copy_job */
    { 0xA0100004, 0x00000001, 1, 0xA010002C, 1, 60 },            /* MIPU, the picture for the JPEG (0x90252C7A, 0x902516E2) */
    { 0xA4200200, 0x00000001, 1, 0xA420002C, 1, 72 },            /* Sflt, a filter of the reduced picture (0x90143180, 0x90142D7C) */
};

/* +0x1B0 and +0x1B4 first and last byte of the input, +0x1BC its line; +0x230, 0x234 and 0x23C the same of the output */
static void copy_job(D5300State *s)
{
    uint32_t from = reg_at(s, 0xA07001B0)->value, last = reg_at(s, 0xA07001B4)->value, in = reg_at(s, 0xA07001BC)->value;
    uint32_t to = reg_at(s, 0xA0700230)->value, end = reg_at(s, 0xA0700234)->value, out = reg_at(s, 0xA070023C)->value;

    if (s->log) {
        fprintf(s->log, "COPY %08x-%08x, %u a line, to %08x-%08x, %u a line\n", from, last, in, to, end, out);
    }
    if (in != out || !in || last - from != end - to || from < RAM_BASE || last < from || last - RAM_BASE >= RAM_SIZE || to < RAM_BASE
        || end - RAM_BASE >= RAM_SIZE) {
        error_report("d5300: a copy job is not modelled");
        return;
    }
    g_autofree uint8_t *line = g_malloc(last - from + 1);
    address_space_read(&address_space_memory, from, MEMTXATTRS_UNSPECIFIED, line, last - from + 1);
    address_space_write(&address_space_memory, to, MEMTXATTRS_UNSPECIFIED, line, last - from + 1);
}

#define DSP_BASE     0xA1300000

static void stub_done(void *opaque)
{
    Stub *u = opaque;

    if (stubs[u->index].start == 0xA0700040) {
        copy_job(u->s);
    }

    u->status |= stubs[u->index].bits;
    reg_at(u->s, stubs[u->index].status)->value = u->status;
    qemu_irq_raise(u->s->irq[stubs[u->index].irq]);
}

static void stub_written(D5300State *s, uint32_t addr, uint32_t value)
{
    for (int i = 0; i < NUM_DSP; i++) {
        if (addr == DSP_BASE + 0x100000 * i + 4 && !value) {     /* out of reset: the DSP reports once when its program runs (wait at 0x900FF018) */
            timer_mod(s->dsp[i].timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1 * SCALE_MS);
        }
    }
    for (int i = 0; i < NUM_STUB; i++) {
        if (addr == stubs[i].status) {
            s->stub[i].status &= ~value;
            reg_at(s, addr)->value = s->stub[i].status;
            if (!s->stub[i].status) {
                qemu_irq_lower(s->irq[stubs[i].irq]);
            }
        }
        if (addr == stubs[i].start && (value & stubs[i].mask) == stubs[i].value) {
            if (s->log) {
                fprintf(s->log, "STUB %08x\n", addr);
            }
            timer_mod(s->stub[i].timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 2 * SCALE_MS);
        }
    }
}

/*
 * The two DSPs (Xtensa; DspDriver.cpp at 0x90039C00, 0x90340E00 to 0x90341420). Their programs are copied by the DMA controller to 0xBC020000 and 0xB8000000.
 * Mailbox 0xAC200000, a byte a word: message at 0 (10 bytes for DSP 0: command, 3 bytes, address of the parameters, most significant byte first), answer of
 * DSP n at 0x800 (n + 1); +0x400 doorbell (bit n + 1), +0x404 answered (bit n + 1; GIC 144). Control 0xA1300000 + 0x100000 n, +4 reset, +0x48 1: waiting.
 */
#define DSP_MAIL     0xAC200000
#define DSP_IRQ      144

static void dsp_done(void *opaque)
{
    Dsp *d = opaque;
    uint32_t *m = d->s->dsp_mail, *answer = m + 0x800 / 4 * (d->index + 1) + (d->index ? 10 : 0);

    answer[1] = 0;
    m[0x404 / 4] |= 2 << d->index;
    qemu_irq_raise(d->s->irq[DSP_IRQ]);
}

static uint64_t dsp_mail_read(void *opaque, hwaddr off, unsigned size)
{
    return ((D5300State *)opaque)->dsp_mail[off / 4];
}

static void dsp_mail_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    D5300State *s = opaque;
    uint32_t *m = s->dsp_mail;

    if (off == 0x404) {
        m[0x404 / 4] &= ~value;
        if (!m[0x404 / 4]) {
            qemu_irq_lower(s->irq[DSP_IRQ]);
        }
        return;
    }
    m[off / 4] = value;
    for (int i = 0; off == 0x400 && i < NUM_DSP; i++) {
        if (value & (2 << i)) {
            uint32_t *b = m + (i ? 10 : 0);

            if (s->log) {
                fprintf(s->log, "DSP %d message", i);
                for (int k = 0; k < (i ? 6 : 10); k++) {
                    fprintf(s->log, " %02x", b[k] & 0xFF);
                }
                fputc('\n', s->log);
                if (s->trace) {                                  /* the parameters that the message points to */
                    uint32_t at = b[4] << 24 | b[5] << 16 | b[6] << 8 | b[7], word;

                    for (int k = 0; !i && k < 0x40; k += 4) {
                        address_space_read(&address_space_memory, at + k, MEMTXATTRS_UNSPECIFIED, &word, 4);
                        fprintf(s->log, "%s %08x%s", k % 32 ? "" : "DSP parameters", word, k % 32 == 28 ? "\n" : "");
                    }
                }
            }
            timer_mod(s->dsp[i].timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 2 * SCALE_MS);
        }
    }
}

static const MemoryRegionOps dsp_mail_ops = {
    .read = dsp_mail_read,
    .write = dsp_mail_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void add_dsp(D5300State *s)
{
    static const struct { const char *name; hwaddr base, size; } ram[] = {
        { "d5300.dsp-shared", 0xB8000000, 512 * KiB }, { "d5300.dsp0", 0xBC000000, 256 * KiB }, { "d5300.dsp1", 0xBE000000, 256 * KiB },
    };

    for (int i = 0; i < ARRAY_SIZE(ram); i++) {
        memory_region_init_ram(&s->dsp_ram[i], NULL, ram[i].name, ram[i].size, &error_fatal);
        memory_region_add_subregion(get_system_memory(), ram[i].base, &s->dsp_ram[i]);
    }
    memory_region_init_io(&s->dsp_mr, OBJECT(s), &dsp_mail_ops, s, "d5300.dsp-mail", 0x2000);
    memory_region_add_subregion(get_system_memory(), DSP_MAIL, &s->dsp_mr);
    for (int i = 0; i < NUM_DSP; i++) {
        s->dsp[i].s = s;
        s->dsp[i].index = i;
        s->dsp[i].timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, dsp_done, &s->dsp[i]);
        Reg *r = reg_at(s, 0xA1300048 + 0x100000 * i);
        r->or_mask = 1;
        r->answered = true;
    }
    for (int i = 0; i < NUM_STUB; i++) {
        s->stub[i].s = s;
        s->stub[i].index = i;
        s->stub[i].timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, stub_done, &s->stub[i]);
    }
}

/*
 * RAW compressor (RawDriver.cpp, RawDriver_configure 0x90289BBE, interrupt 0x902893AC; GIC 106). What it does to a pixel is in the firmware too, which
 * encodes the start of the line after the split again (0x90289786). +4 start, +0x20 mask, +0x2C status (0x40 done), +0x40 lossy, +0x44 1: 14 bits,
 * 2: 12 bits packed, +0x4C width, +0x50 height, +0x58 first predictor, +0x5C codes (left in 16 bits) and +0xA0 their lengths, +0xE8 and +0x12C those after
 * the split, +0x170 bits dropped after the split from the third length on, +0xE4 most bytes, +0x1AC a split is allowed, +0x1B0 bits a pixel after it,
 * +0x1BC the row of the split and 1 more, +0x1C0 bytes written, +0x1C4 input, +0x1CC its line, +0x1D0 output, +0x1D4 its last byte, +0x200 curve of 257 values.
 * When it splits is inferred: when the rest, at a fixed size, would no longer fit. Register +0x1B4 is not used here.
 */
#define RAW_BASE     0xA0E00000
#define RAW_IRQ      106

typedef struct {
    uint8_t *out;
    uint64_t bits, size;
} RawOut;

static void raw_put(RawOut *o, uint32_t v, unsigned n)
{
    while (n--) {
        if (o->bits / 8 < o->size) {
            o->out[o->bits / 8] |= (v >> n & 1) << (7 - o->bits % 8);
        }
        o->bits++;
    }
}

static void raw_line(RawUnit *u, RawOut *o, const uint8_t *line, int y, bool split, int vpred[2][2])
{
    uint32_t *r = u->reg, width = r[0x4C / 4];
    unsigned bits = r[0x44 / 4] == 1 ? 14 : 12;
    int hpred[2] = { 0 };

    for (int x = 0; x < width; x++) {
        int v = get_pixel(line, x, bits), d, size, drop = 0, mag;
        int *pred = x < 2 ? &vpred[y & 1][x] : &hpred[x & 1];

        if (r[0x40 / 4] & 1) {                                   /* 0x902896BE: between the points of the curve, rounded */
            int i = v >> (bits - 8), part = v & ((1 << (bits - 8)) - 1);
            int a = lduw_le_p((uint8_t *)&r[0x200 / 4] + 2 * i), b = lduw_le_p((uint8_t *)&r[0x200 / 4] + 2 * i + 2);

            v = a + (part * (b - a) * 10 / (1 << (bits - 8)) + 5) / 10;
        }
        d = v - *pred;
        size = 32 - clz32(ABS(d));
        if (size > 14) {
            error_report_once("d5300: a difference is too large for the RAW compressor");
            size = 14;
        }
        if (split && size >= 2) {
            drop = r[0x170 / 4 + size - 2];
        }
        raw_put(o, r[(split ? 0xE8 : 0x5C) / 4 + size] >> (16 - r[(split ? 0x12C : 0xA0) / 4 + size]), r[(split ? 0x12C : 0xA0) / 4 + size]);
        mag = ABS(d) >> drop;                                    /* 0x9028959A */
        raw_put(o, (d < 0 ? -mag - 1 : mag) & ((1u << (size - drop)) - 1), size - drop);
        if (drop) {
            v = *pred + (d < 0 ? -1 : 1) * ((mag << drop) + (1 << (drop - 1)));
            v = CLAMP(v, d < 0 ? -(1 << bits) + 1 : INT_MIN, d < 0 ? INT_MAX : (1 << bits) - 1);
        }
        hpred[x & 1] = v;
        if (x < 2) {
            vpred[y & 1][x] = v;
        }
    }
}

static void raw_done(void *opaque)
{
    RawUnit *u = opaque;
    uint32_t *r = u->reg, width = r[0x4C / 4], height = r[0x50 / 4], from = r[0x1C4 / 4], to = r[0x1D0 / 4], stride = r[0x1CC / 4], split = 0;
    bool lossy = r[0x40 / 4] & 1;
    RawOut o = { .size = r[0x1D4 / 4] - to + 1 };
    int vpred[2][2], first[2][2];
    g_autofree uint8_t *line = NULL, *bytes = NULL;

    if (!width || width > 8192 || !height || height > 8192 || stride > 16384 || o.size > RAM_SIZE || from < RAM_BASE || to < RAM_BASE
        || from + (uint64_t)stride * height > RAM_BASE + (uint64_t)RAM_SIZE || to + o.size > RAM_BASE + (uint64_t)RAM_SIZE) {
        error_report("d5300: the RAW compressor's registers make no sense");
        return;
    }
    vpred[0][0] = vpred[0][1] = vpred[1][0] = vpred[1][1] = r[0x58 / 4];
    line = g_malloc0(2 * width + stride + 16);
    o.out = bytes = g_malloc0(o.size);
    for (int y = 0; y < height; y++) {
        uint64_t start = o.bits;

        address_space_read(&address_space_memory, from + y * stride, MEMTXATTRS_UNSPECIFIED, line, stride);
        memcpy(first, vpred, sizeof(first));
        raw_line(u, &o, line, y, split, vpred);
        if (lossy && !split && y && r[0x1AC / 4] & 1 && o.bits + (uint64_t)(height - y - 1) * width * r[0x1B0 / 4] > 8ull * r[0xE4 / 4]) {
            split = y;                                           /* the line again, in the other way */
            memcpy(vpred, first, sizeof(first));
            memset(bytes + (start + 7) / 8, 0, o.size - (start + 7) / 8);
            if (start % 8) {
                bytes[start / 8] &= 0xFF00 >> (start % 8);
            }
            o.bits = start;
            raw_line(u, &o, line, y, true, vpred);
        }
    }
    while (o.bits % 8) {
        raw_put(&o, 1, 1);                                       /* ones to the byte's end, from how 0x90289732 looks for the end */
    }
    if (o.bits / 8 > o.size) {
        error_report("d5300: the RAW compressor ran out of space");
        o.bits = 8 * o.size;
    }
    address_space_write(&address_space_memory, to, MEMTXATTRS_UNSPECIFIED, bytes, o.bits / 8);
    r[0x1BC / 4] = split ? split + 1 : 0;                        /* the driver takes 1 away, but not on a chip with 0x1311 at 0xA3422000 */
    r[0x1C0 / 4] = o.bits / 8;
    if (u->s->log) {
        fprintf(u->s->log, "RAW input is %s\n", from != u->s->front.frame ? "another buffer than the frame writer's" :
                front_sum(&u->s->front) == u->s->front.frame_sum ? "the frame, unchanged" : "the frame, changed");
        fprintf(u->s->log, "RAW from %08x, to %08x, %u x %u, %u bits, %s, %" PRIu64 " bytes, split at %u\n", from, to, width, height,
                r[0x44 / 4] == 1 ? 14 : 12, lossy ? "lossy" : "lossless", o.bits / 8, split);
        fprintf(u->s->log, "RAW data sum %08x\n", (uint32_t)crc32(0, bytes, o.bits / 8));
    }
    r[0x2C / 4] |= 0x40;
    qemu_set_irq(u->s->irq[RAW_IRQ], (r[0x2C / 4] & r[0x20 / 4]) != 0);
}

static uint64_t raw_read(void *opaque, hwaddr off, unsigned size)
{
    return ((RawUnit *)opaque)->reg[off / 4];
}

static void raw_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    RawUnit *u = opaque;
    uint32_t *r = &u->reg[off / 4], was = *r;

    front_log(u->s, RAW_BASE + off, value);
    *r = off == 0x2C ? was & ~value : value;
    if (off == 4 && value & 1) {
        timer_mod(u->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 100 * SCALE_MS);
    }
    qemu_set_irq(u->s->irq[RAW_IRQ], (u->reg[0x2C / 4] & u->reg[0x20 / 4]) != 0);
}

static const MemoryRegionOps raw_ops = {
    .read = raw_read,
    .write = raw_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void add_raw(D5300State *s)
{
    RawUnit *u = &s->raw;

    u->s = s;
    u->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, raw_done, u);
    memory_region_init_io(&u->mr, OBJECT(s), &raw_ops, u, "d5300.raw", sizeof(u->reg));
    memory_region_add_subregion(get_system_memory(), RAW_BASE, &u->mr);
}

/*
 * Job 9 of the unit at 0xA0600000 ("Ftfo"; 0x9021AD9A), the star eater, in vertical slices: +0x416C 0x11A2 for 14 bits and 0x119A for 12, +0x41F0 three
 * factors (0x100 is 1; bits 28- a shift), +0x44E0-44F8 limits (0x7FF, full scale with that shift: inferred, and photos show no smaller one), +0x4470 first
 * and last column that is written, +0x8604 and +0xB604 input and output, +0x8614 and +0xB614 a line. What it does to a pixel is the rule of the photos
 * (docs/emulation.md): the largest and the smallest of the neighbours of the same colour, 8 for red and blue, 12 for green; a pixel above M + (M - m)
 * becomes M and one below m - (M - m) becomes m. Job 14 (0x1A0, and 0x198 by analogy) takes away a dark frame first (+0x9604; minus black, +0x40AC, on both, plus black,
 * +0x40CC). That it filters too is inferred from the filter's settings and the two lines of delay (+0x4494), which are as in job 9. What it does at the picture's edge is not known: there it looks at fewer neighbours.
 */
static bool star_job(ColourUnit *u)
{
    uint32_t *r = u->reg, width = r[0x4484 / 4], height = r[0x4488 / 4], from = r[0x8604 / 4], to = r[0xB604 / 4], in = r[0x8614 / 4], out = r[0xB614 / 4];
    bool dark = r[0x416C / 4] == 0x1A0 || r[0x416C / 4] == 0x198;
    unsigned bits = r[0x416C / 4] == 0x11A2 || r[0x416C / 4] == 0x1A0 ? 14 : r[0x416C / 4] == 0x119A || dark ? 12 : 0, first = r[0x4470 / 4] >> 16, last = r[0x4470 / 4] & 0xFFFF;
    g_autofree uint16_t *a = NULL, *b = NULL;
    g_autofree uint8_t *line = NULL;
    unsigned changed = 0;

    if (!bits || !width || width > 1024 || height < 8 || height > 8192 || last >= width || first > last || in > 16384 || out > 16384 || from < RAM_BASE
        || to < RAM_BASE || to + (uint64_t)out * height > RAM_BASE + (uint64_t)RAM_SIZE || from + (uint64_t)in * height > RAM_BASE + (uint64_t)RAM_SIZE) {
        return false;
    }
    a = g_new(uint16_t, width * height);
    b = g_new(uint16_t, width);
    line = g_malloc0(2 * width + 16);
    for (int y = 0; y < height; y++) {
        address_space_read(&address_space_memory, from + y * in, MEMTXATTRS_UNSPECIFIED, line, 2 * width);
        for (int x = 0; x < width; x++) {
            a[y * width + x] = get_pixel(line, x, bits);
        }
        if (dark) {
            address_space_read(&address_space_memory, r[0x9604 / 4] + y * r[0x9614 / 4], MEMTXATTRS_UNSPECIFIED, line, 2 * width);
            for (int x = 0; x < width; x++) {
                int v = a[y * width + x] - get_pixel(line, x, bits) + (int16_t)r[0x40CC / 4];

                a[y * width + x] = CLAMP(v, 0, (1 << bits) - 1);
            }
        }
    }
    for (int y = 0; y < height; y++) {
        for (int x = 0; x < width; x++) {
            int green = (x + y) & 1, hi = 0, lo = 0xFFFF, v = a[y * width + x], t;

            for (int dy = -2; dy <= 2; dy++) {
                for (int dx = -2; dx <= 2; dx++) {
                    bool far = !(dx & 1) && !(dy & 1) && (dx || dy), diagonal = green && (dx & 1) && (dy & 1);

                    if ((far || diagonal) && y + dy >= 0 && y + dy < height && x + dx >= 0 && x + dx < width) {
                        int n = a[(y + dy) * width + x + dx];

                        hi = MAX(hi, n);
                        lo = MIN(lo, n);
                    }
                }
            }
            t = ((hi - lo) * (int)(r[0x41F0 / 4] & 0xFFFF)) >> 8;
            b[x] = v > hi + t ? hi : v < lo - t ? lo : v;
            changed += x >= first && x <= last && b[x] != v;
        }
        memset(line, 0, 2 * width + 16);
        put_pixels(line, b + first, last - first + 1, bits);
        address_space_write(&address_space_memory, to + y * out, MEMTXATTRS_UNSPECIFIED, line, (last - first + 1) * (bits == 14 ? 4 : 3) / 2);
    }
    if (u->s->log) {
        fprintf(u->s->log, "STAR from %08x, to %08x, %u x %u, columns %u to %u, %u bits, factors %08x: %u pixels changed\n", from, to, width, height, first, last,
                bits, r[0x41F0 / 4], changed);
        if (dark) {
            fprintf(u->s->log, "STAR dark frame %08x\n", r[0x9604 / 4]);
        }
    }
    return true;
}
