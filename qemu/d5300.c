/*
 * A research machine for Nikon D5300 firmware C 1.03 (EXPEED 4). Not a model of the real camera.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * CPU, interrupt controller, timers, GPIO (PL061) and serial ports (PL022) are QEMU's parts,
 * and so are the SD host and card. The NOR flash, the system timers, the A/D converter, the frame timing
 * of the display, serial unit 0 with block 0 at its other end, and the JPEG, warp and colour units as far as playback uses them, are modelled
 * here. The graphics processor only reports its jobs as done.
 * Every other register is plain storage, with three aids:
 * - an answer file with lines "ADDRESS OR-MASK [AND-MASK]" in hexadecimal, applied to reads;
 * - edits=RECIPE.json, a patch recipe (patch/) applied to the memory of this machine only, after its old bytes are checked;
 * - guessing: a register read over 64 times in a row from one place, without a write and without a pause, steps through candidate values.
 * It contains no firmware. See docs/emulation.md.
 */
#include "qemu/osdep.h"
#include <math.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <zlib.h>
#include "qapi/error.h"
#include "qapi/qmp/qdict.h"
#include "qapi/qmp/qjson.h"
#include "qapi/qmp/qlist.h"
#include "qapi/qmp/qobject.h"
#include "qapi/qmp/qstring.h"
#include "qemu/cutils.h"
#include "qemu/error-report.h"
#include "qemu/main-loop.h"
#include "qemu/module.h"
#include "qemu/timer.h"
#include "qemu/units.h"
#include "exec/address-spaces.h"
#include "hw/arm/boot.h"
#include "hw/boards.h"
#include "hw/core/cpu.h"
#include "hw/cpu/a9mpcore.h"
#include "hw/irq.h"
#include "hw/or-irq.h"
#include "hw/loader.h"
#include "hw/qdev-properties.h"
#include "hw/sd/sd.h"
#include "hw/sd/sdhci.h"
#include "hw/ssi/ssi.h"
#include "hw/sysbus.h"
#include "sysemu/blockdev.h"
#include "sysemu/reset.h"
#include "sysemu/sysemu.h"
#include "target/arm/cpu.h"

#define FLASH_BASE   0x90000000
#define FLASH_SIZE   (32 * MiB)
#define SECTOR       (128 * KiB)
#define MAIN_BASE    0x90020000
#define RAM_BASE     0x10000000
#define RAM_SIZE     (512 * MiB)
#define IO_BASE      0xA0000000
#define IO_SIZE      0x0E000000          /* up to the Cortex-A9 private block */
#define IO2_BASE     0xB0000000
#define IO2_SIZE     0x10000000
#define PRIVATE_BASE 0xAE000000
#define NUM_IRQ      256
#define NUM_CPU      2
#define GPIO_BASE    0xA3400000          /* inputs, not ready bits: never guessed */
#define SSP_BASE     0xA3203000          /* PL022, three of them seen */
#define NUM_SSP      3
#define GUESS_PAUSE  (200 * SCALE_US)
#define TIMER_BASE   0xA3004000
#define TIMER_HZ     50000000            /* inferred: the system tick is set to 50,000 counts */
#define TIMER_IRQ    132
#define NUM_TIMER    10
#define TIMER_START  0x174
#define NUM_PORT     25                  /* GPIO ports, PL061, at GPIO_BASE + 0x1000 (n + 1) */
#define GPIO_IRQ     160
#define SERIAL_BASE  0xA3100000          /* serial unit 0: the link to block 0 ("Kr" in the firmware) */
#define SERIAL_IRQ   142
#define ADC_BASE     0xA3420000
#define ADC_IRQ      185
#define ADC_VALUE    0x200               /* invented: the middle of 10 bits, on every channel */
#define DISPLAY_BASE 0xA1000000          /* HDMI and video at 0, LCD at 0x8000 */
#define NUM_EVENT    5                   /* four line matches and the frame start */
#define FRAME_NS     16683333            /* inferred from 525 lines: 59.94 frames a second */
#define JPEG_BASE    0xA0B00000          /* two JPEG units, 1 MiB apart: "M" and "S" in the firmware's names */
#define JPEG_IRQ     96                  /* 96, 97, 98 and 99, 100, 101: the unit, its input DMA, its output DMA (vectors 0x80-0x85) */
#define NUM_JPEG     2
#define WARP_BASE(i) ((i) ? 0xA0800000 : 0xA0A00000)
#define WARP_IRQ(i)  ((i) ? 90 : 107)    /* the unit; + 4 and + 5: its output DMAs (vectors 0x7A-0x7F and 0x8B-0x90) */
#define NUM_WARP     2
#define NUM_STUB     4                   /* units that only report their jobs as done */
#define NUM_DSP      2
#define COLOUR_BASE  0xA0600000          /* the tasks call it Ftfo */
#define COLOUR_IRQ   78                  /* the unit; 79-81 its input DMAs, 82 and 83 its output DMAs */
#define DMA_BASE     0xA1610000          /* a standard DMA controller (PL330; code: the programs built at 0x90340640) */
#define DMA_IRQ      50                  /* events; 51: faults */
#define NUM_DMA_EVENT 32
#define SD_BASE      0xA1700000          /* a standard SD host (SDHCI) */
#define SD_IRQ       156                 /* commands and transfers; 157: card put in or taken out */
#define SD_INSERT    0x40
#define SD_REMOVE    0x80
#define SD_WAKE_INSERT 2
#define SD_WAKE_REMOVE 4
#define LAYER_BASE   0xA100A000          /* four layers of the LCD, 0x1000 apart */
#define GPU_BASE     0xA1100000
#define GPU_IRQ      127
#define VG_BASE      0xA11F0000          /* not in the camera: where replaced OpenVG functions trap */
#define VG_MAX       256
#define RAM_CODE     0x1003CE00          /* the GUI code, copied from flash at start-up */
#define RAM_CODE_LEN 0xDCA40
#define RAM_CODE_SRC 0x914D5C20
#define LINK_CHUNK   0x80
#define LINK_QUEUE   256

#define TYPE_D5300_MACHINE MACHINE_TYPE_NAME("d5300")
OBJECT_DECLARE_SIMPLE_TYPE(D5300State, D5300_MACHINE)

typedef struct {
    int64_t last_read;
    uint32_t value, or_mask, and_mask, last_pc, count;
    bool answered, seen, guessing;
} Reg;

typedef struct {
    D5300State *s;
    hwaddr base;
} Window;

/* ten channels; channel 9 is the system tick */
typedef struct {
    D5300State *s;
    QEMUTimer *timer;
    int64_t period, due;
    int index;
    unsigned missed;
    bool done;
} Channel;

/* a message from block 0: sent at the start, some time later, or when command "after" has arrived */
typedef struct {
    uint8_t cmd, len, after, data[255];
    bool reply;
    unsigned ms;
    QEMUTimer *timer;
} Message;

/* for experiments: bytes written to memory some time after the first message */
typedef struct {
    uint32_t addr;
    uint8_t len, data[64];
    unsigned ms;
    QEMUTimer *timer;
} Poke;

typedef enum { LINK_IDLE, LINK_HEADER, LINK_DATA, LINK_STATUS, LINK_END, LINK_PAUSE } LinkPhase;

/* serial unit 0 and the processor at its other end, which is the bus master */
typedef struct {
    D5300State *s;
    MemoryRegion mr;
    QEMUTimer *timer, *watchdog;
    qemu_irq request;                    /* port 0xD pin 7: high while block 0 wants or has a transaction */
    uint32_t reg[0x400];
    Message script[LINK_QUEUE];
    int scripted;
    Poke poke[LINK_QUEUE];
    int pokes;
    uint8_t queue[LINK_QUEUE];           /* indexes into script */
    unsigned head, tail;
    LinkPhase phase;
    const Message *out;
    uint8_t in[256], in_cmd, in_len, sum_in, sum_out;
    unsigned sent;
    bool ready_low, armed, started, checked;
} Link;

typedef struct {
    struct Display *d;
    QEMUTimer *timer;
    int index;
} DisplayEvent;

typedef struct Display {
    D5300State *s;
    MemoryRegion mr;
    qemu_irq irq;
    int64_t start;
    uint32_t reg[0x400];
    DisplayEvent event[NUM_EVENT];
} Display;

typedef struct {
    D5300State *s;
    MemoryRegion mr;
    QEMUTimer *timer;
    int index;
    uint32_t reg[0xC00];
} JpegUnit;

typedef struct {
    D5300State *s;
    MemoryRegion mr;
    QEMUTimer *timer;
    int index;
    uint32_t reg[0x9000 / 4];
} WarpUnit;

typedef struct {
    D5300State *s;
    MemoryRegion mr;
    QEMUTimer *timer;
    uint32_t reg[0xD000 / 4];
} ColourUnit;

typedef enum { REST, READY, OPEN, CLOSED, READOUT } ReleaseState;

typedef struct {
    D5300State *s;
    MemoryRegion mr, timing_mr;
    QEMUTimer *timer, *sync, *answer;
    uint32_t reg[0x10000 / 4], timing[0x400];
    ReleaseState state;
    int level, frames;
    int64_t rose, exposure;
    uint32_t frame, frame_size;
    uint64_t frame_sum;
    bool line;
} FrontEnd;

typedef struct {
    D5300State *s;
    MemoryRegion mr;
    QEMUTimer *timer;
    uint32_t reg[0x400];
} RawUnit;

typedef struct {
    D5300State *s;
    QEMUTimer *timer;
    int index;
    uint32_t status;
} Stub;

typedef struct {
    D5300State *s;
    QEMUTimer *timer;
    int index;
} Dsp;

typedef enum { NOR_READ, NOR_UNLOCK1, NOR_UNLOCK2, NOR_ERASE, NOR_ERASE1, NOR_ERASE2, NOR_WORD, NOR_COUNT, NOR_BUFFER, NOR_CONFIRM,
               NOR_ID, NOR_CFI } NorState;

struct D5300State {
    MachineState parent_obj;
    ARMCPU *cpu[NUM_CPU];
    A9MPPrivState mpcore;
    MemoryRegion flash, low, io, io2, scu_mail;
    Window win, win2, mail;
    MemoryRegion timers;
    uint32_t timer_reg[0x400];
    Channel channel[NUM_TIMER];
    qemu_irq irq[NUM_IRQ];
    DeviceState *port[NUM_PORT];
    Link link;
    Display display[2];
    SDHCIState *sdhci;
    JpegUnit jpeg[NUM_JPEG];
    WarpUnit warp[NUM_WARP];
    ColourUnit colour;
    FrontEnd front;
    RawUnit raw;
    Stub stub[NUM_STUB];
    Dsp dsp[NUM_DSP];
    MemoryRegion dsp_mr, dsp_ram[3];
    uint32_t dsp_mail[0x800];
    MemoryRegion layers;
    uint32_t layer_reg[0x1000];
    MemoryRegion adc, gpu;
    QEMUTimer *gpu_timer;
    uint32_t gpu_reg[0x400];
    unsigned gpu_lists;
    uint32_t adc_reg[0x800];
    GHashTable *regs;
    char *main_image, *loader, *answers, *iolog, *link_script, *nor_file, *edits, *vg_socket, *screen, *sensor, *watch;
    int screen_fd;
    int vg_fd;
    QemuMutex vg_lock;
    MemoryRegion vg;
    uint32_t vg_s0[2];
    NorState nor;
    int nor_fd;
    unsigned nor_count;
    uint32_t nor_low, nor_high;
    bool guess, usb, layer_trace, trace;
    MemoryRegion watch_mr, eoi;
    uint8_t *watch_ptr;
    uint32_t watch_from, watch_to;
    GHashTable *watched;
    FILE *log;
};

static Reg *reg_at(D5300State *s, uint32_t addr)
{
    Reg *r = g_hash_table_lookup(s->regs, GUINT_TO_POINTER(addr));

    if (!r) {
        r = g_new0(Reg, 1);
        r->and_mask = UINT32_MAX;
        g_hash_table_insert(s->regs, GUINT_TO_POINTER(addr), r);
    }
    return r;
}

static uint32_t current_pc(void)
{
    if (!current_cpu) {
        return 0;
    }
    cpu_restore_state(current_cpu, current_cpu->mem_io_pc);
    return ARM_CPU(current_cpu)->env.regs[15];
}

/* bits that the code waits for, read at the waiting places (see docs/emulation.md): always ready */
static const struct { uint32_t addr, ready; } ready_bits[] = {
    { 0xA200001C, 0x80000000 }, { 0xA2000020, 0x80000000 }, { 0xA2000024, 0x80000000 }, { 0xA2000028, 0x80000000 },
    { 0xA200002C, 0x80000000 }, { 0xA20000FC, 0x80000000 },              /* 0x90328C24: clocks, by their look */
    { 0xA12000F8, 0x00000010 },                                          /* 0x90328748: memory controller, by its look */
};

static void stub_written(D5300State *s, uint32_t addr, uint32_t value);

static uint64_t io_read(void *opaque, hwaddr off, unsigned size)
{
    Window *w = opaque;
    D5300State *s = w->s;
    uint32_t addr = w->base + off, pc = current_pc();
    Reg *r = reg_at(s, addr & ~3);
    uint32_t v;

    if (s->log && !r->seen) {
        fprintf(s->log, "R %08x %08x pc %08x\n", addr, r->value, pc);
    }
    r->seen = true;
    if (s->guess && !r->answered && w != &s->mail && (addr & 0xFFFE0000) != GPIO_BASE) {
        static const uint32_t fixed[] = { 0xFFFFFFFF, 0, 1, 0x80000000 };

        int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);

        r->count = r->last_pc == pc && now - r->last_read < GUESS_PAUSE ? r->count + 1 : 0;   /* a periodic check is not a wait */
        r->last_pc = pc;
        r->last_read = now;
        if (r->count > 64 && r->count % 16 == 0) {
            unsigned n = (r->count / 16) % 34;

            r->value = n < 4 ? fixed[n] : 1u << (n - 3);
            if (s->log && !r->guessing) {
                fprintf(s->log, "GUESS %08x pc %08x\n", addr & ~3, pc);
                fflush(s->log);
            }
            r->guessing = true;
        }
    }
    v = (r->value & r->and_mask) | r->or_mask;
    return size == 4 ? v : extract32(v, (addr & 3) * 8, size * 8);
}

static void io_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    Window *w = opaque;
    D5300State *s = w->s;
    uint32_t addr = w->base + off;
    Reg *r = reg_at(s, addr & ~3);

    if (s->log && (!r->seen || (s->trace && s->front.exposure))) {
        fprintf(s->log, "W %08x %08x pc %08x\n", addr, (uint32_t)value, current_pc());
    }
    r->seen = true;
    r->count = 0;
    r->value = size == 4 ? value : deposit32(r->value, (addr & 3) * 8, size * 8, value);
    stub_written(s, addr, value);
}

static const MemoryRegionOps io_ops = {
    .read = io_read,
    .write = io_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
    .impl = { .min_access_size = 1, .max_access_size = 4 },
};

static uint32_t *timer_reg(Channel *c, unsigned off)
{
    return &c->s->timer_reg[(0x180 + 0x80 * c->index + off) / 4];
}

static void channel_expired(void *opaque)
{
    Channel *c = opaque;

    if (c->s->timer_reg[0x20 * (c->index + 1) / 4]) {        /* interrupt enabled */
        qemu_irq_raise(c->s->irq[TIMER_IRQ + c->index]);
    }
    if (*timer_reg(c, 0x38)) {                               /* once only, +0x3C times; the start bit stays set (code: 0x90105870, 0x901059F6) */
        c->done = true;
        return;
    }
    c->due += c->period;
    if (c->period >= SCALE_MS) {                             /* QEMU itself was held up, as when a frame is copied: these are made up for */
        int64_t late = (qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) - c->due) / c->period;

        if (late > 0) {
            c->missed += late;
            c->due += late * c->period;
        }
    }
    timer_mod(c->timer, c->due);
}

static void channel_start(Channel *c)
{
    c->period = muldiv64(((uint64_t)*timer_reg(c, 8) + 1) * ((uint64_t)*timer_reg(c, 4) + 1), NANOSECONDS_PER_SECOND, TIMER_HZ);
    c->period = MAX(c->period, 10 * SCALE_US);
    c->due = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + c->period;
    c->done = false;
    c->missed = 0;
    timer_mod(c->timer, c->due);
    if (c->s->log) {
        fprintf(c->s->log, "TIMER %d period %" PRId64 " ns\n", c->index, c->period);
    }
}

static uint64_t timer_read(void *opaque, hwaddr off, unsigned size)
{
    D5300State *s = opaque;

    if (off >= 0x180 && off < 0x180 + 0x80 * NUM_TIMER && (off & 0x7F) == 0xC) {     /* count (offset inferred) */
        Channel *c = &s->channel[(off - 0x180) / 0x80];
        int64_t left = timer_pending(c->timer) ? c->due - qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) : c->period;

        return muldiv64(c->period - left, TIMER_HZ, NANOSECONDS_PER_SECOND) / ((uint64_t)*timer_reg(c, 4) + 1);
    }
    return s->timer_reg[off / 4];
}

static void timer_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    D5300State *s = opaque;
    uint32_t was = s->timer_reg[off / 4];

    s->timer_reg[off / 4] = value;
    if (off >= 0x20 && off < 0x20 * (NUM_TIMER + 1) && (off & 0x1F) == 0xC) {        /* interrupt clear */
        Channel *c = &s->channel[off / 0x20 - 1];

        qemu_irq_lower(s->irq[TIMER_IRQ + c->index]);
        if (c->missed) {
            c->missed--;
            qemu_irq_raise(s->irq[TIMER_IRQ + c->index]);
        }
    } else if (off >= 0x180 && off < 0x180 + 0x80 * NUM_TIMER && !(off & 0x7F)) {    /* 1 and then 0: from the beginning */
        Channel *c = &s->channel[(off - 0x180) / 0x80];

        if (value & 1) {
            timer_del(c->timer);
            c->done = false;
        } else if (was & 1 && s->timer_reg[TIMER_START / 4] & (1u << c->index)) {
            channel_start(c);
        }
    } else if (off == TIMER_START) {
        for (int i = 0; i < NUM_TIMER; i++) {
            Channel *c = &s->channel[i];

            if (!(value & (1u << i))) {
                timer_del(c->timer);
                c->done = false;
            } else if (!timer_pending(c->timer) && !c->done) {
                channel_start(c);
            }
        }
    }
}

static const MemoryRegionOps timer_ops = {
    .read = timer_read,
    .write = timer_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

/*
 * The NOR flash, a Spansion S29GL256 by the three ID words the firmware tests (code: 0x1003BEB8, 0x1003BFAC, 0x1003C390): AMD
 * commands on 16 bits, 128 KB sectors. Programming and erasing take no time, so the array itself answers status reads.
 * The IDs and the write buffer size (2^9 bytes) are in a camera's RAM at 0x1033AE48. With nor=FILE the whole flash is kept in that file, except the firmware and loader, which
 * are put over it at each start.
 */
static void nor_mode(D5300State *s, NorState state)
{
    bool was = s->nor == NOR_ID || s->nor == NOR_CFI, is = state == NOR_ID || state == NOR_CFI;

    s->nor = state;
    if (was != is) {
        memory_region_rom_device_set_romd(&s->flash, !is);
    }
}

static void nor_changed(D5300State *s, uint32_t off, uint32_t size, const char *what)
{
    uint8_t *mem = memory_region_get_ram_ptr(&s->flash);

    memory_region_flush_rom_device(&s->flash, off, size);
    if (s->nor_fd >= 0 && pwrite(s->nor_fd, mem + off, size, off) != size) {
        error_report("d5300: cannot write %s", s->nor_file);
    }
    if (s->log) {
        fprintf(s->log, "NOR %s %08x length %x\n", what, FLASH_BASE + off, size);
    }
}

static uint64_t nor_read(void *opaque, hwaddr off, unsigned size)
{
    D5300State *s = opaque;
    static const uint16_t id[16] = { 0x0001, 0x227E, [14] = 0x2222, [15] = 0x2201 };
    unsigned word = extract32(off, 1, 8);

    if (s->nor == NOR_ID) {
        return word < 16 ? id[word] : 0;
    }
    return word == 0x10 ? 'Q' : word == 0x11 ? 'R' : word == 0x12 ? 'Y' : word == 0x2A ? 9 : 0;
}

static void nor_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    D5300State *s = opaque;
    uint8_t *mem = memory_region_get_ram_ptr(&s->flash), cmd = value;
    unsigned word = extract32(off, 1, 11);

    switch (s->nor) {
    case NOR_WORD:
    case NOR_BUFFER:
        for (int i = 0; i < size; i++) {
            mem[off + i] &= value >> (8 * i);
        }
        if (s->nor == NOR_WORD) {
            nor_mode(s, NOR_READ);
            nor_changed(s, off, size, "program");
            return;
        }
        s->nor_low = MIN(s->nor_low, off);
        s->nor_high = MAX(s->nor_high, off + size);
        s->nor_count -= size / 2;
        if (!s->nor_count) {
            s->nor = NOR_CONFIRM;
        }
        return;
    case NOR_COUNT:
        s->nor_count = value + 1;
        s->nor_low = UINT32_MAX;
        s->nor_high = 0;
        s->nor = NOR_BUFFER;
        return;
    case NOR_CONFIRM:
        nor_mode(s, NOR_READ);
        nor_changed(s, s->nor_low, s->nor_high - s->nor_low, "program");
        return;
    case NOR_ERASE2:
        nor_mode(s, NOR_READ);
        if (cmd == 0x30) {
            off &= ~(hwaddr)(SECTOR - 1);
            memset(mem + off, 0xFF, SECTOR);
            nor_changed(s, off, SECTOR, "erase");
        }
        return;
    default:
        break;
    }
    if (cmd == 0xF0) {
        nor_mode(s, NOR_READ);
    } else if (cmd == 0x98 && (word & 0xFF) == 0x55) {
        nor_mode(s, NOR_CFI);
    } else if (cmd == 0xAA && word == 0x555) {
        nor_mode(s, s->nor == NOR_ERASE ? NOR_ERASE1 : NOR_UNLOCK1);
    } else if (cmd == 0x55 && word == 0x2AA && (s->nor == NOR_UNLOCK1 || s->nor == NOR_ERASE1)) {
        nor_mode(s, s->nor == NOR_ERASE1 ? NOR_ERASE2 : NOR_UNLOCK2);
    } else if (s->nor == NOR_UNLOCK2) {
        nor_mode(s, cmd == 0x90 ? NOR_ID : cmd == 0x80 ? NOR_ERASE : cmd == 0xA0 ? NOR_WORD : cmd == 0x25 ? NOR_COUNT : NOR_READ);
    } else if (s->log) {
        fprintf(s->log, "NOR ignored %08x = %04x in state %d\n", (uint32_t)(FLASH_BASE + off), (uint32_t)value, s->nor);
    }
}

static const MemoryRegionOps nor_ops = {
    .read = nor_read,
    .write = nor_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 4 },
    .impl = { .min_access_size = 1, .max_access_size = 2 },
};

static void add_nor(D5300State *s)
{
    uint8_t *mem;

    memory_region_init_rom_device_nomigrate(&s->flash, OBJECT(s), &nor_ops, s, "d5300.flash", FLASH_SIZE, &error_fatal);
    memory_region_add_subregion(get_system_memory(), FLASH_BASE, &s->flash);
    mem = memory_region_get_ram_ptr(&s->flash);
    memset(mem, 0xFF, FLASH_SIZE);
    s->nor_fd = -1;
    if (s->nor_file) {
        s->nor_fd = open(s->nor_file, O_RDWR | O_CREAT, 0600);
        if (s->nor_fd < 0) {
            error_report("d5300: cannot open %s", s->nor_file);
            exit(1);
        }
        if (read(s->nor_fd, mem, FLASH_SIZE) != FLASH_SIZE) {            /* a new file: an erased flash */
            memset(mem, 0xFF, FLASH_SIZE);
            if (pwrite(s->nor_fd, mem, FLASH_SIZE, 0) != FLASH_SIZE) {
                error_report("d5300: cannot write %s", s->nor_file);
                exit(1);
            }
        }
    }
}

/* puts a file into the flash memory; a firmware file is never written */
static void load_flash(D5300State *s, const char *file, uint32_t off)
{
    uint8_t *mem = memory_region_get_ram_ptr(&s->flash);
    g_autofree char *data = NULL;
    gsize size;

    if (!file || !g_file_get_contents(file, &data, &size, NULL) || size > FLASH_SIZE - off) {
        error_report("d5300: cannot load %s", file ? file : "the decoded block 1, given with -M d5300,main=FILE");
        exit(1);
    }
    memcpy(mem + off, data, size);
}

static unsigned hex_bytes(const char *hex, uint8_t *out, unsigned max)
{
    unsigned n = 0, v;

    while (n < max && sscanf(hex + 2 * n, "%2x", &v) == 1) {
        out[n++] = v;
    }
    return hex[2 * n] ? 0 : n;
}

static void apply_edits(D5300State *s)
{
    uint8_t *mem = memory_region_get_ram_ptr(&s->flash);
    g_autofree char *text = NULL;
    Error *err = NULL;
    QObject *root;
    QList *list;
    QListEntry *e;

    if (!g_file_get_contents(s->edits, &text, NULL, NULL)) {
        error_report("d5300: cannot read %s", s->edits);
        exit(1);
    }
    root = qobject_from_json(text, &err);
    list = root && qobject_to(QDict, root) ? qdict_get_qlist(qobject_to(QDict, root), "edits") : NULL;
    if (!list) {
        error_report("d5300: no list of edits in %s", s->edits);
        exit(1);
    }
    QLIST_FOREACH_ENTRY(list, e) {
        QDict *d = qobject_to(QDict, qlist_entry_obj(e));
        const char *at = d ? qdict_get_try_str(d, "address") : NULL;

        if (!at || !qdict_get_try_str(d, "old") || !qdict_get_try_str(d, "new")) {
            error_report("d5300: an edit in %s without address, old or new", s->edits);
            exit(1);
        }
        uint32_t addr = strtoul(at, NULL, 16);
        uint8_t old[64], new[64];
        unsigned n = hex_bytes(qdict_get_str(d, "old"), old, 64);

        if (!n || hex_bytes(qdict_get_str(d, "new"), new, 64) != n || addr < MAIN_BASE || addr - FLASH_BASE + n > FLASH_SIZE ||
            memcmp(mem + addr - FLASH_BASE, old, n)) {
            error_report("d5300: the old bytes at %08x are not as %s says", addr, s->edits);
            exit(1);
        }
        memcpy(mem + addr - FLASH_BASE, new, n);
        if (s->log) {
            fprintf(s->log, "EDIT %08x length %x\n", addr, n);
        }
    }
    qobject_unref(root);
}

/*
 * Graphics in another process. With vg=SOCKET the entry points that the other end names are replaced, in this machine's copy of the
 * flash, by a stub that reads VG_BASE + 8 n (the result, r0) and VG_BASE + 8 n + 4 (s0). The read sends n, r0-r15 and s0-s15 and waits
 * for both results. The other end works on the same RAM (memory-backend=), so that has to be a shared file.
 */
static bool vg_io(D5300State *s, void *buf, size_t size, bool out)
{
    for (size_t done = 0; done < size; ) {
        ssize_t n = out ? write(s->vg_fd, (char *)buf + done, size - done) : read(s->vg_fd, (char *)buf + done, size - done);

        if (n <= 0) {
            return false;
        }
        done += n;
    }
    return true;
}

static uint64_t vg_read(void *opaque, hwaddr off, unsigned size)
{
    D5300State *s = opaque;
    CPUARMState *env = &ARM_CPU(current_cpu)->env;
    uint32_t msg[33], answer[2] = { 0, 0 };

    if (off & 4) {
        return s->vg_s0[current_cpu->cpu_index];
    }
    msg[0] = off / 8;
    memcpy(&msg[1], env->regs, 64);
    for (int i = 0; i < 16; i++) {
        msg[17 + i] = env->vfp.zregs[i / 4].d[(i / 2) & 1] >> (32 * (i & 1));
    }
    bql_unlock();                                                /* the rest of the machine goes on while the other end draws */
    qemu_mutex_lock(&s->vg_lock);
    if (s->vg_fd >= 0 && !(vg_io(s, msg, sizeof(msg), true) && vg_io(s, answer, sizeof(answer), false))) {
        error_report("d5300: the graphics process has gone");
        s->vg_fd = -1;
    }
    qemu_mutex_unlock(&s->vg_lock);
    bql_lock();
    s->vg_s0[current_cpu->cpu_index] = answer[1];
    return answer[0];
}

static void vg_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
}

static const MemoryRegionOps vg_ops = {
    .read = vg_read,
    .write = vg_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void add_vg(D5300State *s)
{
    uint8_t *mem = memory_region_get_ram_ptr(&s->flash);
    struct sockaddr_un addr = { .sun_family = AF_UNIX };
    uint32_t count, entry[VG_MAX];

    pstrcpy(addr.sun_path, sizeof(addr.sun_path), s->vg_socket);
    s->vg_fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (s->vg_fd < 0 || connect(s->vg_fd, (struct sockaddr *)&addr, sizeof(addr)) < 0 || !vg_io(s, &count, 4, false) || count > VG_MAX ||
        !vg_io(s, entry, 4 * count, false)) {
        error_report("d5300: no graphics process at %s", s->vg_socket);
        exit(1);
    }
    for (uint32_t i = 0; i < count; i++) {
        uint32_t stub[] = { 0xE59FC008, 0xE59C0000, 0xED9C0A01, 0xE12FFF1E, VG_BASE + 8 * i };
        /* ldr ip, [pc, #8]; ldr r0, [ip]; vldr s0, [ip, #4]; bx lr */

        if (entry[i] < RAM_CODE || entry[i] + sizeof(stub) > RAM_CODE + RAM_CODE_LEN || (entry[i] & 3)) {
            error_report("d5300: cannot replace a function at %08x", entry[i]);
            exit(1);
        }
        memcpy(mem + (RAM_CODE_SRC - FLASH_BASE) + (entry[i] - RAM_CODE), stub, sizeof(stub));
    }
    qemu_mutex_init(&s->vg_lock);
    memory_region_init_io(&s->vg, OBJECT(s), &vg_ops, s, "d5300.vg", 8 * VG_MAX);
    memory_region_add_subregion_overlap(get_system_memory(), VG_BASE, &s->vg, 10);
}

/*
 * The card slot. The firmware has one handler for command and transfer interrupts (0x901922B0) and one for a card put in or taken out
 * (0x9019218C), which it enables as wake-up events (+0x2B). QEMU's host has a single line, so it is split here.
 */
static void sd_interrupt(void *opaque, int n, int level)
{
    D5300State *s = opaque;
    SDHCIState *h = s->sdhci;
    uint32_t change = SD_INSERT | SD_REMOVE;

    qemu_set_irq(s->irq[SD_IRQ], (h->norintsts & h->norintsigen & ~change) || (h->errintsts & h->errintsigen));
    qemu_set_irq(s->irq[SD_IRQ + 1], (h->norintsts & h->norintsigen & change) || ((h->norintsts & SD_INSERT) && (h->wakcon & SD_WAKE_INSERT)) ||
                 ((h->norintsts & SD_REMOVE) && (h->wakcon & SD_WAKE_REMOVE)));
}

static void add_card_slot(D5300State *s)
{
    DeviceState *dev = qdev_new(TYPE_SYSBUS_SDHCI);
    DriveInfo *drive = drive_get(IF_SD, 0, 0);

    s->sdhci = SYSBUS_SDHCI(dev);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, SD_BASE);
    sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0, qemu_allocate_irq(sd_interrupt, s, 0));
    if (drive) {
        DeviceState *card = qdev_new(TYPE_SD_CARD);

        qdev_prop_set_drive_err(card, "drive", blk_by_legacy_dinfo(drive), &error_fatal);
        qdev_realize_and_unref(card, qdev_get_child_bus(dev, "sd-bus"), &error_fatal);
    }
}

/*
 * A JPEG unit. Registers, by the driver's code (0x9033E9E8-0x903400DC) and by the accesses seen:
 * +0x00 mode (9 decode, 1 encode), +0x04 command (1 start, 4 and 0x80 reset), +0x1C-0x28 height and width read from the file, a byte each,
 * +0x38 interrupt mask and +0x3C status (0x40 done, 0x20 and 0x80 error; written back with the bit cleared).
 * At +0x1000 the DMA that reads memory and at +0x2000 the one that writes it: +0x04 enable, +0x20 mask, +0x28 set by software, +0x2C status
 * (2 the end, 0x8000 set by software; written back to clear), +0x30 clear, +0x34 busy, +0x40 start, +0x44 stop, +0x604 and +0x608 first and last address, +0x614 bytes a line.
 * Encoding: +0x80 most bytes (with bit 0x100 of the mask), +0x84 bytes written, +0x8C pixels, +0xCC bit 0 too many bytes, +0x400 quantisers,
 * +0x800 Huffman tables (0x400 apart, AC at +0x80). The end is reported whatever the mask, which is 0 then.
 * The time a picture takes is not known. The firmware's handler for the output's end wants the unit's interrupt handled first.
 */
#include "d5300-jpeg.c.inc"

static void jpeg_update(JpegUnit *u)
{
    int irq = JPEG_IRQ + 3 * u->index;

    qemu_set_irq(u->s->irq[irq], (u->reg[0x3C / 4] & (u->reg[0x38 / 4] | 0x40)) || u->reg[0xCC / 4] & 1);
    for (int d = 1; d <= 2; d++) {
        uint32_t *r = u->reg + 0x1000 * d / 4;

        qemu_set_irq(u->s->irq[irq + d], (r[0x2C / 4] & r[0x20 / 4]) != 0);
    }
}

static bool jpeg_run(JpegUnit *u)
{
    uint32_t from = u->reg[0x1604 / 4], to = u->reg[0x1608 / 4], out = u->reg[0x2604 / 4], last = u->reg[0x2608 / 4];
    uint32_t stride = u->reg[0x2614 / 4], width = (u->reg[0x2610 / 4] >> 16) * 16;
    g_autofree uint8_t *in = NULL;
    Jpeg j;
    bool ok;

    if (from < RAM_BASE || to < from || to - RAM_BASE >= RAM_SIZE || out < RAM_BASE || last < out || last - RAM_BASE >= RAM_SIZE) {
        return false;
    }
    in = g_malloc(to - from + 1);
    address_space_read(&address_space_memory, from, MEMTXATTRS_UNSPECIFIED, in, to - from + 1);
    ok = jpeg_decode(&j, in, to - from + 1);
    if (u->s->log) {
        fprintf(u->s->log, "JPEG %d: %08x-%08x, %s, %d x %d, %d x %d, %d parts, to %08x-%08x, %d a line, %d pixels a line\n", u->index, from, to,
                ok ? "decoded" : "error", j.width, j.height, j.hmax, j.vmax, j.n, out, last, stride, width);
    }
    u->reg[0x1C / 4] = j.height >> 8;
    u->reg[0x20 / 4] = j.height & 0xFF;
    u->reg[0x24 / 4] = j.width >> 8;
    u->reg[0x28 / 4] = j.width & 0xFF;
    if (ok) {
        uint32_t decoded = j.mcux * 8 * j.hmax;
        uint32_t pixels = MIN(width, decoded);
        g_autofree uint8_t *line = g_malloc0(2 * decoded + 4);

        for (int y = 0; y < j.mcuy * 8 * j.vmax && out + y * stride + 2 * pixels - 1 <= last; y++) {
            jpeg_line(&j, y, decoded, line);
            address_space_write(&address_space_memory, out + y * stride, MEMTXATTRS_UNSPECIFIED, line, 2 * pixels);
        }
    }
    jpeg_free(&j);
    return ok;
}

typedef struct {
    uint32_t from, stride, bytes;
    uint8_t *line;
} JpegIn;

static const uint8_t *jpeg_input(void *opaque, int y)
{
    JpegIn *in = opaque;

    address_space_read(&address_space_memory, in->from + y * in->stride, MEMTXATTRS_UNSPECIFIED, in->line, in->bytes);
    return in->line;
}

static bool jpeg_run_encoder(JpegUnit *u)
{
    uint32_t from = u->reg[0x1604 / 4], stride = u->reg[0x1614 / 4], out = u->reg[0x2604 / 4], last = u->reg[0x2608 / 4];
    int mcux = u->reg[0x1610 / 4] >> 16, mcuy = mcux ? u->reg[0x8C / 4] / (128 * mcux) : 0;
    int width = u->reg[0x24 / 4] << 8 | u->reg[0x28 / 4], height = u->reg[0x1C / 4] << 8 | u->reg[0x20 / 4];
    JpegIn in = { from, stride, 32 * mcux, NULL };
    GByteArray *a;
    bool ok;

    if (!mcuy || mcux > 512 || mcuy > 1024 || out < RAM_BASE || last < out || last - RAM_BASE >= RAM_SIZE || from < RAM_BASE
        || from + (uint64_t)stride * 8 * mcuy > RAM_BASE + (uint64_t)RAM_SIZE) {
        error_report("d5300: a job of the JPEG encoder is not modelled");
        return false;
    }
    in.line = g_malloc0(in.bytes);
    a = jpeg_encode(u->reg + 0x400 / 4, u->reg + 0x800 / 4, width, height, mcux, mcuy, jpeg_input, &in);
    ok = a->len <= last - out + 1;
    address_space_write(&address_space_memory, out, MEMTXATTRS_UNSPECIFIED, a->data, MIN(a->len, last - out + 1));
    u->reg[0x84 / 4] = a->len;
    if (u->s->log) {
        fprintf(u->s->log, "JPEG %d: from %08x, %d x %d, to %08x, %u bytes, limit %u\n", u->index, from, width, height, out, a->len, u->reg[0x80 / 4]);
    }
    if (u->reg[0x38 / 4] & 0x100 && a->len > u->reg[0x80 / 4]) {
        u->reg[0xCC / 4] |= 1;
    }
    g_byte_array_free(a, true);
    g_free(in.line);
    return ok;
}

static void jpeg_done(void *opaque)
{
    JpegUnit *u = opaque;

    u->reg[0x1034 / 4] &= ~2u;
    u->reg[0x2034 / 4] &= ~2u;
    u->reg[0x3C / 4] |= (u->reg[0] == 9 ? jpeg_run(u) : jpeg_run_encoder(u)) ? 0x40 : 0x20;
    jpeg_update(u);
}

static uint64_t jpeg_read(void *opaque, hwaddr off, unsigned size)
{
    JpegUnit *u = opaque;

    if (u->s->log) {
        fprintf(u->s->log, "R %08x %08x pc %08x\n", (unsigned)(JPEG_BASE + u->index * MiB + off), u->reg[off / 4], current_pc());
    }
    return u->reg[off / 4];
}

static void jpeg_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    JpegUnit *u = opaque;
    uint32_t *r = &u->reg[off / 4], was = *r;
    uint32_t *dma = u->reg + (off & 0x3000) / 4;

    if (u->s->log) {
        fprintf(u->s->log, "W %08x %08x pc %08x\n", (unsigned)(JPEG_BASE + u->index * MiB + off), (unsigned)value, current_pc());
    }
    *r = value;
    if (off == 0xCC) {
        *r = was & ~value;
    } else if (off == 0x3C) {
        *r = was & value;
        if (was & ~value & 0x40 && u->reg[0x2004 / 4]) {     /* the unit's end was handled: now the last of the output is written */
            u->reg[0x202C / 4] |= 2;
        }
    } else if (off == 4 && value & 0x80) {
        timer_del(u->timer);
        u->reg[0x3C / 4] = 0;
    } else if (off >= 0x1000) {
        switch (off & 0xFFF) {
        case 0x28:                                          /* seen: 0 at the start, 0x8000 to raise it */
            dma[0x2C / 4] |= value & 0x8000;
            break;
        case 0x2C:
            *r = was & ~value;
            break;
        case 0x30:
            dma[0x2C / 4] &= ~value;
            break;
        case 0x40:
            if (value & 1) {
                dma[0x34 / 4] |= 2;
                if ((off == 0x2040 && u->reg[0] == 9 && u->reg[1] == 1) || (off == 0x1040 && u->reg[0] == 1 && u->reg[1] == 1)) {
                    timer_mod(u->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1 * SCALE_MS + 10ll * u->reg[0x8C / 4]);
                }
            }
            break;
        case 0x44:
            if (value & 1) {                                /* ends, and says so */
                timer_del(u->timer);
                dma[0x34 / 4] &= ~2u;
                dma[0x2C / 4] |= 2;
            }
            break;
        }
    }
    jpeg_update(u);
}

static const MemoryRegionOps jpeg_ops = {
    .read = jpeg_read,
    .write = jpeg_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void add_jpeg(D5300State *s)
{
    for (int i = 0; i < NUM_JPEG; i++) {
        JpegUnit *u = &s->jpeg[i];

        u->s = s;
        u->index = i;
        u->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, jpeg_done, u);
        memory_region_init_io(&u->mr, OBJECT(s), &jpeg_ops, u, "d5300.jpeg", sizeof(u->reg));
        memory_region_add_subregion(get_system_memory(), JPEG_BASE + i * MiB, &u->mr);
    }
}

/*
 * The "AfnRs" unit (AfnRsDriver.cpp), two of them: it takes a 4:2:2 picture through a table of source positions, halves it some times,
 * and scales it. Registers, by the driver's code (0x90039338, 0x900FD632) and the accesses seen:
 * +0x04 start, +0x20 mask and +0x2C status (2 done), +0x40 control (0x200 use the table, 0x40000 << n reduce to 1 / 2^n, bits 26-27 turn),
 * +0x48 source, +0x4C table, +0x60 source lines and pixels a line, +0x64 blocks of 8 x 8 down and across, +0x68 format (4: 4:2:2 and 0: Y, Cb, Cr of 8 bits).
 * +0x4040, 48, 50, 58, A0, A8, 74 the first output: size before scaling - 1, size - 1, step across and down, first position across and down
 * (1/1024), address. +0x4044, 4C, 5C, 64, AC, B4, 78 the same of the second. At +0x6000 and +0x7000 their DMAs, +0x800 bytes a line.
 * The table has a pair y, x for each corner of a block, in 1/256 of a source pixel (seen). The picture is taken bilinearly; the real filter is not known.
 * Control 0x4000 << n writes the picture before scaling, 1 / 2^n in size, to +0x50 + 4 n with the second DMA; formats are 4:2:2, 8 bits, there too.
 * The turns: 3 is a quarter clockwise (a photo with Exif orientation 6 comes out upright so); 1 and 2 are inferred. Other formats are not modelled.
 */
static void warp_update(WarpUnit *u)
{
    int irq = WARP_IRQ(u->index);

    qemu_set_irq(u->s->irq[irq], (u->reg[0x2C / 4] & u->reg[0x20 / 4]) != 0);
    qemu_set_irq(u->s->irq[irq + 4], (u->reg[0x602C / 4] & u->reg[0x6020 / 4]) != 0);
    qemu_set_irq(u->s->irq[irq + 5], (u->reg[0x702C / 4] & u->reg[0x7020 / 4]) != 0);
}

typedef struct {
    uint8_t *data;
    int lines, pixels, bytes, across, down, turn;
    int32_t *table;
} WarpIn;

/* channel: 0 Y, 1 Cb, 2 Cr */
static float warp_sample(const WarpIn *in, float x, float y, int channel)
{
    bool pairs = in->bytes == 2;
    int step = pairs ? (channel ? 4 : 2) : 3, offset = pairs && channel == 2 ? 3 : channel;
    int last = (pairs && channel ? in->pixels / 2 : in->pixels) - 1, stride = in->pixels * in->bytes;

    x = pairs && channel ? x / 2 : x;
    int x0 = floorf(x), y0 = floorf(y);
    float fx = x - x0, fy = y - y0;
    const uint8_t *a = in->data + CLAMP(y0, 0, in->lines - 1) * stride + offset, *b = in->data + CLAMP(y0 + 1, 0, in->lines - 1) * stride + offset;
    int p = CLAMP(x0, 0, last) * step, q = CLAMP(x0 + 1, 0, last) * step;

    return (a[p] * (1 - fx) + a[q] * fx) * (1 - fy) + (b[p] * (1 - fx) + b[q] * fx) * fy;
}

typedef struct {
    uint32_t to, stride;
    int width, height, xstep, ystep, x0, y0, halve;
} WarpOut;

static void warp_output(WarpUnit *u, const WarpOut *o, const WarpIn *in)
{
    int k = MAX(1, 1 << o->halve >> 1);
    g_autofree uint8_t *line = NULL;

    if (u->s->log) {
        fprintf(u->s->log, "WARP %d: to %08x, %d x %d, %d a line, steps %d %d, first %d %d, 1/%d\n", u->index, o->to, o->width, o->height, o->stride,
                o->xstep, o->ystep, o->x0, o->y0, 1 << o->halve);
    }
    if (o->to < RAM_BASE || o->to + (uint64_t)o->height * o->stride > RAM_BASE + (uint64_t)RAM_SIZE || o->width > 8192 || o->height > 8192) {
        error_report("d5300: warp unit %d: output %08x, %d x %d", u->index, o->to, o->width, o->height);
        return;
    }
    line = g_malloc(2 * o->width + 2);
    for (int y = 0; y < o->height; y++) {
        for (int x = 0; x < o->width; x++) {
            float sum[2] = { 0, 0 };

            for (int i = 0; i < k * k; i++) {
                float bx, px = ((o->x0 + (float)x * o->xstep) / 1024 + (i % k + 0.5f) / k) * (1 << o->halve) - 0.5f;
                float py = ((o->y0 + (float)y * o->ystep) / 1024 + (i / k + 0.5f) / k) * (1 << o->halve) - 0.5f;

                if (in->table) {
                    bx = CLAMP(px / 8, 0, in->across - 0.001f);
                    float by = CLAMP(py / 8, 0, in->down - 0.001f);
                    int cx = bx, cy = by;
                    const int32_t *c = in->table + 2 * (cy * (in->across + 1) + cx), *d = c + 2 * (in->across + 1);

                    bx -= cx;
                    by -= cy;
                    py = ((c[0] * (1 - bx) + c[2] * bx) * (1 - by) + (d[0] * (1 - bx) + d[2] * bx) * by) / 256;
                    px = ((c[1] * (1 - bx) + c[3] * bx) * (1 - by) + (d[1] * (1 - bx) + d[3] * bx) * by) / 256;
                }
                switch (in->turn) {
                case 1:
                    bx = in->pixels - 1 - py, py = px, px = bx;
                    break;
                case 2:
                    px = in->pixels - 1 - px, py = in->lines - 1 - py;
                    break;
                case 3:
                    bx = py, py = in->lines - 1 - px, px = bx;
                    break;
                }
                sum[0] += warp_sample(in, px, py, 0);
                sum[1] += warp_sample(in, px, py, 1 + (x & 1));
            }
            line[2 * x] = sum[0] / (k * k) + 0.5f;
            line[2 * x + 1] = sum[1] / (k * k) + 0.5f;
        }
        address_space_write(&address_space_memory, o->to + y * o->stride, MEMTXATTRS_UNSPECIFIED, line, 2 * o->width);
    }
}

static void warp_done(void *opaque)
{
    WarpUnit *u = opaque;
    uint32_t *r = u->reg, control = r[0x40 / 4];
    uint32_t format = r[0x68 / 4], lines = r[0x60 / 4] >> 16, pitch = (r[0x60 / 4] & 0xFFFF) * (format & 4 ? 2 : 3);
    uint32_t across = r[0x64 / 4] & 0xFFFF, down = r[0x64 / 4] >> 16, corners = (across + 1) * (down + 1);
    uint32_t from = r[0x48 / 4];
    g_autofree uint8_t *src = NULL;
    g_autofree int32_t *table = NULL;

    if (u->s->log) {
        fprintf(u->s->log, "WARP %d: control %08x, from %08x, table %08x, %d x %d, blocks %d x %d, format %x\n", u->index, control, from,
                r[0x4C / 4], r[0x60 / 4] & 0xFFFF, lines, across, down, format);
    }
    if (from < RAM_BASE || from + (uint64_t)lines * pitch > RAM_BASE + (uint64_t)RAM_SIZE || !pitch || !lines || format & ~0x15544
        || (control & 0x3C000 && !(format & 0x15540))) {
        error_report("d5300: warp unit %d: not modelled (control %08x, format %x)", u->index, control, format);
    } else {
        WarpIn in = { src = g_malloc(lines * pitch + 8), lines, r[0x60 / 4] & 0xFFFF, format & 4 ? 2 : 3, across, down, control >> 26 & 3 };
        address_space_read(&address_space_memory, from, MEMTXATTRS_UNSPECIFIED, src, lines * pitch);
        if (control & 0x200) {
            in.table = table = g_malloc(corners * 8);
            address_space_read(&address_space_memory, r[0x4C / 4], MEMTXATTRS_UNSPECIFIED, table, corners * 8);
        }
        for (int n = 0; n < 2; n++) {
            if (r[0x406C / 4] & (n ? 0x100 : 0x1000)) {
                uint32_t *c = r + (0x4050 + 12 * n) / 4, size = r[(0x4048 + 4 * n) / 4];
                WarpOut o = { r[(0x4074 + 4 * n) / 4], r[(0x6800 + 0x1000 * n) / 4], (size & 0xFFFF) + 1, (size >> 16) + 1, c[0], c[2],
                              c[0x50 / 4] & 0xFFFFFF, c[0x58 / 4] & 0xFFFFFF, 0 };

                while (o.halve < 3 && (across * 8) >> o.halve > (r[(0x4040 + 4 * n) / 4] & 0xFFFF) + 1) {
                    o.halve++;
                }
                warp_output(u, &o, &in);
            }
        }
        for (int n = 0; n < 4; n++) {
            if (control & 0x4000 << n) {
                WarpOut o = { r[0x50 / 4 + n], r[0x7800 / 4], (across * 8) >> n, (down * 8) >> n, 1024, 1024, 0, 0, n };

                warp_output(u, &o, &in);
            }
        }
    }
    r[0x2C / 4] |= 2;
    for (int n = 0; n < 2; n++) {
        if (r[(0x6004 + 0x1000 * n) / 4] & 1) {
            r[(0x602C + 0x1000 * n) / 4] |= 2;
        }
    }
    warp_update(u);
}

static uint64_t warp_read(void *opaque, hwaddr off, unsigned size)
{
    WarpUnit *u = opaque;

    return u->reg[off / 4];
}

static void warp_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    WarpUnit *u = opaque;
    uint32_t *r = &u->reg[off / 4], was = *r;

    if (u->s->log) {
        fprintf(u->s->log, "W %08x %08x pc %08x\n", (unsigned)(WARP_BASE(u->index) + off), (unsigned)value, current_pc());
    }
    *r = (off & 0xFFF) == 0x2C ? was & ~value : value;
    if (off == 4 && value & 1) {
        timer_mod(u->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1 * SCALE_MS + 2ll * (u->reg[0x60 / 4] >> 16) * (u->reg[0x60 / 4] & 0xFFFF));
    }
    warp_update(u);
}

static const MemoryRegionOps warp_ops = {
    .read = warp_read,
    .write = warp_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void add_warp(D5300State *s)
{
    for (int i = 0; i < NUM_WARP; i++) {
        WarpUnit *u = &s->warp[i];

        u->s = s;
        u->index = i;
        u->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, warp_done, u);
        memory_region_init_io(&u->mr, OBJECT(s), &warp_ops, u, "d5300.warp", sizeof(u->reg));
        memory_region_add_subregion(get_system_memory(), WARP_BASE(i), &u->mr);
    }
}

/*
 * The unit at 0xA0600000 has some 30 jobs (0x9021B954), each a set of about 120 registers. Modelled, and told by the buffer sizes: 4:2:2 to 32-bit
 * colour (jobs 4, 5 and 6), 4:2:2 to Y, Cb, Cr of 8 bits and back (7), and R, G, B of 8 bits to 4:2:2 (3; its matrix is at +0x4224). +0x400C start, +0x4234 a matrix of three rows of four (1/256, 12 bits signed), +0x4444 the order of the output's
 * bytes (three bits each: 0xFAC688 as they are, 0xFAC298 second and fourth exchanged. A, B, G, R for the second follows from the image format VG_sRGBA_8888
 * the firmware gives; A, R, G, B for the first is inferred from it),
 * +0x4484 and 88 size; +0x8604 and 608 input; +0xB600 bit 0 and +0xB60C, 614 a line's bytes and their distance, +0xB604 and 608 output.
 * Each DMA has +0x20 mask and +0x2C status. Other jobs are reported and end without a result; jobs 9 and 14 are in d5300-capture.c.inc.
 */
static void colour_update(ColourUnit *u)
{
    for (int i = 0; i <= 5; i++) {
        uint32_t *r = u->reg + (i ? 0x7000 + 0x1000 * i : 0x4000) / 4;

        qemu_set_irq(u->s->irq[COLOUR_IRQ + i], (r[0x2C / 4] & r[0x20 / 4]) != 0);
    }
}

static int colour_row(const uint32_t *row, const uint8_t *v, int add)
{
    int sum = 128;

    for (int i = 0; i < 3; i++) {
        sum += v[i] * sextract32(row[i], 0, 12);
    }
    return CLAMP((sum >> 8) + add, 0, 255);
}

static bool star_job(ColourUnit *u);

static void colour_done(void *opaque)
{
    ColourUnit *u = opaque;
    uint32_t *r = u->reg, width = r[0x4484 / 4], height = r[0x4488 / 4];
    uint32_t from = r[0x8604 / 4], to = r[0xB604 / 4], pixels = width * height;
    uint32_t in_size = pixels && width < 8192 && height < 8192 ? (r[0x8608 / 4] - from + 1) / pixels : 0;
    uint32_t stride = r[0xB600 / 4] & 1 ? r[0xB614 / 4] : 0;
    uint32_t out_size = stride ? r[0xB60C / 4] / width : in_size ? (r[0xB608 / 4] - to + 1) / pixels : 0;
    bool exchange = r[0x4444 / 4] == 0xFAC298;

    stride = stride ? stride : out_size * width;
    if (star_job(u)) {
        r[0x402C / 4] |= 1;
        r[0x802C / 4] |= 3;
        r[0xB02C / 4] |= 3;
        colour_update(u);
        return;
    }
    if (u->s->log) {
        fprintf(u->s->log, "COLOUR: from %08x, to %08x, %d x %d, %d to %d bytes a pixel, %d a line, order %08x\n", from, to, width, height, in_size,
                out_size, stride, r[0x4444 / 4]);
    }
    if (!(r[0x8004 / 4] & 1) || !(r[0xB004 / 4] & 1) || !((in_size == 2 && (out_size == 3 || out_size == 4)) || (in_size == 3 && out_size == 2))
        || from < RAM_BASE || to < RAM_BASE || from + (uint64_t)in_size * pixels > RAM_BASE + (uint64_t)RAM_SIZE
        || to + (uint64_t)height * stride > RAM_BASE + (uint64_t)RAM_SIZE) {
        if (u->s->log) {
            fprintf(u->s->log, "COLOUR: not modelled: start %08x, mode %08x, in %08x %08x %08x, out %08x %08x\n", r[0x4000 / 4], r[0x4480 / 4],
                    r[0x8604 / 4], r[0x9604 / 4], r[0xA604 / 4], r[0xB604 / 4], r[0xC604 / 4]);
        }
        warn_report_once("d5300: a job of the colour unit is not modelled; it ends without a result");
        r[0x402C / 4] |= 1;
        for (int i = 1; i <= 5; i++) {
            if (r[(0x7004 + 0x1000 * i) / 4] & 1) {
                r[(0x702C + 0x1000 * i) / 4] |= 3;
            }
        }
        colour_update(u);
        return;
    }
    g_autofree uint8_t *in = g_malloc(in_size * width + 8), *out = g_malloc(out_size * width + 8);
    for (int y = 0; y < height; y++) {
        address_space_read(&address_space_memory, from + y * in_size * width, MEMTXATTRS_UNSPECIFIED, in, in_size * width);
        for (int x = 0; x < width; x++) {
            uint8_t *o = out + out_size * x;

            if (in_size == 3) {                                  /* R G B by a matrix, or Y Cb Cr, to 4:2:2 */
                const uint8_t *a = in + 3 * (x & ~1), *b = in + 3 * MIN(x | 1, width - 1);
                int chroma = 1 + (x & 1);

                if (r[0x4224 / 4]) {
                    o[0] = colour_row(&r[0x4224 / 4], in + 3 * x, 0);
                    o[1] = (colour_row(&r[(0x4224 + 0x10 * chroma) / 4], a, 128) + colour_row(&r[(0x4224 + 0x10 * chroma) / 4], b, 128) + 1) / 2;
                } else {
                    o[0] = in[3 * x];
                    o[1] = (a[chroma] + b[chroma] + 1) / 2;
                }
                continue;
            }
            int v[3] = { in[2 * x], in[4 * (x / 2) + 1], in[4 * (x / 2) + 3] };
            for (int c = 0; c < 3; c++) {
                int sum = 128;

                if (out_size == 3) {
                    o[c] = v[c];
                    continue;
                }
                for (int i = 0; i < 3; i++) {
                    sum += (v[i] - (i ? 128 : 0)) * sextract32(r[(0x4234 + 0x10 * c) / 4 + i], 0, 12);
                }
                o[exchange ? 3 - c : 1 + c] = CLAMP(sum >> 8, 0, 255);
            }
            if (out_size == 4) {
                o[0] = 255;
            }
        }
        address_space_write(&address_space_memory, to + y * stride, MEMTXATTRS_UNSPECIFIED, out, out_size * width);
    }
    r[0x402C / 4] |= 1;
    r[0x802C / 4] |= 3;
    r[0xB02C / 4] |= 3;
    colour_update(u);
}

static uint64_t colour_read(void *opaque, hwaddr off, unsigned size)
{
    ColourUnit *u = opaque;

    return u->reg[off / 4];
}

static void colour_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    ColourUnit *u = opaque;
    uint32_t *r = &u->reg[off / 4], was = *r;

    if (u->s->log) {
        fprintf(u->s->log, "W %08x %08x pc %08x\n", (unsigned)(COLOUR_BASE + off), (unsigned)value, current_pc());
    }
    *r = (off & 0xFFF) == 0x2C ? was & ~value : value;
    if (off == 0x400C && value & 1) {
        timer_mod(u->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 1 * SCALE_MS + 5ll * u->reg[0x4484 / 4] * u->reg[0x4488 / 4]);
    }
    colour_update(u);
}

static const MemoryRegionOps colour_ops = {
    .read = colour_read,
    .write = colour_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .impl = { .min_access_size = 4, .max_access_size = 4 },
};

static void add_colour(D5300State *s)
{
    ColourUnit *u = &s->colour;

    u->s = s;
    u->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, colour_done, u);
    memory_region_init_io(&u->mr, OBJECT(s), &colour_ops, u, "d5300.colour", sizeof(u->reg));
    memory_region_add_subregion(get_system_memory(), COLOUR_BASE, &u->mr);
}

/* A/D converter (code: 0x9034E1B0): +4 channel, +8 start, +0xC result, +0x1000 interrupt enable, +0x100C interrupt clear */
static uint64_t adc_read(void *opaque, hwaddr off, unsigned size)
{
    D5300State *s = opaque;

    return off == 0xC ? ADC_VALUE : off == 8 ? 0 : s->adc_reg[off / 4];
}

static void adc_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    D5300State *s = opaque;

    s->adc_reg[off / 4] = value;
    if (off == 8 && (value & 1) && (s->adc_reg[0x1000 / 4] & 1)) {       /* a conversion takes no time */
        if (s->log) {
            fprintf(s->log, "ADC channel %u\n", s->adc_reg[1]);
        }
        qemu_irq_raise(s->irq[ADC_IRQ]);
    } else if (off == 0x100C) {
        qemu_irq_lower(s->irq[ADC_IRQ]);
    }
}

static const MemoryRegionOps adc_ops = {
    .read = adc_read,
    .write = adc_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

/*
 * The graphics processor draws nothing here: it has room for every command and reports every job as done (code: 0x100C49F0).
 * +0 and +0x60 free entries, +0xC interrupt mask, +0x10 clear, +0x14 pending, +0x20 busy, +0x50 and +0x54 a command list.
 */
static void gpu_done(void *opaque)
{
    D5300State *s = opaque;

    s->gpu_reg[0x14 / 4] |= s->gpu_reg[0xC / 4];
    qemu_set_irq(s->irq[GPU_IRQ], (s->gpu_reg[0x14 / 4] & s->gpu_reg[0xC / 4]) != 0);
}

static uint64_t gpu_read(void *opaque, hwaddr off, unsigned size)
{
    D5300State *s = opaque;

    return off == 0 || off == 0x60 ? 0x100 : off == 0x20 ? 0 : s->gpu_reg[off / 4];
}

static void gpu_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    D5300State *s = opaque;

    if (off == 0x10) {
        s->gpu_reg[0x14 / 4] &= ~value;
    } else if (off != 0x14) {
        s->gpu_reg[off / 4] = value;
    }
    if (off == 0xC) {
        timer_mod(s->gpu_timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 50 * SCALE_US);
    } else if (off == 0x54 && s->gpu_lists++ < 64 && s->log) {
        fprintf(s->log, "GPU list %08x length %u\n", s->gpu_reg[0x50 / 4], (uint32_t)value + 1);
    }
    qemu_set_irq(s->irq[GPU_IRQ], (s->gpu_reg[0x14 / 4] & s->gpu_reg[0xC / 4]) != 0);
}

static const MemoryRegionOps gpu_ops = {
    .read = gpu_read,
    .write = gpu_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

/*
 * Display timing (code: 0x90343678, 0x90347800). +4 start, +0x20 interrupt mask, +0x2C status (1 clears), +0x9C size of a frame,
 * +0xE0 to +0xEC line matches: pixel in bits 0-12, line in 16-28, kind in 30-31 (not used here). Status bits 4-7 are the line matches,
 * bit 1 the frame start. Nothing is drawn.
 */
static void display_update(Display *d)
{
    qemu_set_irq(d->irq, (d->reg[0x2C / 4] & d->reg[0x20 / 4]) != 0);
}

static void display_schedule(DisplayEvent *e)
{
    Display *d = e->d;
    uint32_t lines = extract32(d->reg[0x9C / 4], 16, 13) + 1, line = e->index < 4 ? extract32(d->reg[0xE0 / 4 + e->index], 16, 13) : 0;
    int64_t now = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL), due = d->start + muldiv64(FRAME_NS, MIN(line, lines - 1), lines);

    if (due <= now) {
        due += ((now - due) / FRAME_NS + 1) * FRAME_NS;
    }
    timer_mod(e->timer, due);
}

static void display_event(void *opaque)
{
    DisplayEvent *e = opaque;

    e->d->reg[0x2C / 4] |= e->index < 4 ? 0x10u << e->index : 2;
    display_update(e->d);
    display_schedule(e);
}

static uint64_t display_read(void *opaque, hwaddr off, unsigned size)
{
    return ((Display *)opaque)->reg[off / 4];
}

static void display_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    Display *d = opaque;
    bool ran = d->reg[1] & 1;

    if (off == 0x2C) {
        d->reg[off / 4] &= ~value;
    } else {
        d->reg[off / 4] = value;
    }
    if (off == 4 && ran != (value & 1)) {
        d->start = qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL);
        for (int i = 0; i < NUM_EVENT; i++) {
            if (value & 1) {
                display_schedule(&d->event[i]);
            } else {
                timer_del(d->event[i].timer);
            }
        }
        if (d->s->log) {
            fprintf(d->s->log, "DISPLAY %d %s\n", d == &d->s->display[1], value & 1 ? "on" : "off");
        }
    } else if (off >= 0xE0 && off < 0xF0 && ran) {
        display_schedule(&d->event[(off - 0xE0) / 4]);
    }
    display_update(d);
}

static const MemoryRegionOps display_ops = {
    .read = display_read,
    .write = display_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

/*
 * Layers of the LCD, 0x1000 apart: storage. +0x620 on, +0x624 and +0x628 first and last address, +0x62C bytes per line; +0xA4 makes the
 * values count (seen in the order of writes). With screen=FILE, "ADDRESS STRIDE" of the layer last set is kept in that file.
 */
static uint64_t layer_read(void *opaque, hwaddr off, unsigned size)
{
    return ((D5300State *)opaque)->layer_reg[off / 4];
}

static void layer_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    D5300State *s = opaque;

    s->layer_reg[off / 4] = value;
    if ((off & 0xFFF) == 0xA4 && s->screen_fd >= 0) {
        uint32_t *l = &s->layer_reg[(off & ~0xFFF) / 4];
        g_autofree char *text = g_strdup_printf("%08x %08x\n", l[0x620 / 4] & 1 ? l[0x624 / 4] : 0, l[0x62C / 4]);

        if (pwrite(s->screen_fd, text, strlen(text), 0) < 0) {
            error_report("d5300: cannot write %s", s->screen);
        }
    }
    if (s->log && s->layer_trace && ((off & 0xFFF) >= 0x600 || (off & 0xFFF) < 0x100) && (off & 0xFFF) < 0x700) {
        fprintf(s->log, "LAYER %" PRId64 " %08x = %08x\n", qemu_clock_get_ms(QEMU_CLOCK_VIRTUAL), (uint32_t)(LAYER_BASE + off), (uint32_t)value);
    }
}

static const MemoryRegionOps layer_ops = {
    .read = layer_read,
    .write = layer_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void add_displays(D5300State *s)
{
    static const int irq[] = { 116, 123 };

    s->screen_fd = s->screen ? open(s->screen, O_RDWR | O_CREAT | O_TRUNC, 0600) : -1;
    memory_region_init_io(&s->layers, OBJECT(s), &layer_ops, s, "d5300.layers", sizeof(s->layer_reg));
    memory_region_add_subregion(get_system_memory(), LAYER_BASE, &s->layers);
    for (int i = 0; i < 2; i++) {
        Display *d = &s->display[i];

        d->s = s;
        d->irq = s->irq[irq[i]];
        for (int k = 0; k < NUM_EVENT; k++) {
            d->event[k] = (DisplayEvent){ .d = d, .index = k };
            d->event[k].timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, display_event, &d->event[k]);
        }
        memory_region_init_io(&d->mr, OBJECT(s), &display_ops, d, "d5300.display", 0x1000);
        memory_region_add_subregion(get_system_memory(), DISPLAY_BASE + 0x8000 * i, &d->mr);
    }
}

/*
 * The link to block 0 (code: KrDriver.cpp; live: the camera's buffers of past transfers). Block 0 raises the request line, the
 * firmware answers with a low ready line (port 0x14 pin 1) each time the serial unit is armed, and both sides exchange:
 * a header (command, length), data in frames of up to 0x80 bytes with a checksum byte after the last data byte, and one status byte.
 * The request falls only after the firmware has raised ready again: it then waits for that fall (0x901417AA). Otherwise a slow guest
 * misses the pulse, and the flag of one transaction counts for the next.
 * The firmware asks for a transaction with a low ready line. A transaction that stops is dropped and tried again, as the firmware's
 * own time-outs expect. Invented: the delays, that time-out, and the checksum formula (both ends agree by design;
 * ~sum is the one the firmware's own software version, 0x1003BBD0, uses).
 */
#include "d5300-capture.c.inc"

static void link_schedule(Link *l, int64_t us)
{
    timer_mod(l->timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + us * SCALE_US);
}

static void link_log(Link *l, const char *what, uint8_t cmd, uint8_t len, const uint8_t *data)
{
    if (l->s->log) {
        fprintf(l->s->log, "LINK %s %02x %02x ", what, cmd, len);
        for (int i = 0; i < len; i++) {
            fprintf(l->s->log, "%02x", data[i]);
        }
        fputc('\n', l->s->log);
    }
}

static void link_queue(Link *l, int i)
{
    if (l->tail - l->head < LINK_QUEUE) {
        l->queue[l->tail++ % LINK_QUEUE] = i;
    }
}

static void link_kick(Link *l)
{
    if (l->phase == LINK_IDLE) {
        if (l->started && !timer_pending(l->timer) && (l->ready_low || l->head != l->tail)) {
            link_schedule(l, l->ready_low ? 500 : 2000);
        }
    } else if (l->phase == LINK_END) {
        if (!l->ready_low) {
            link_schedule(l, 50);
        }
    } else if (l->phase != LINK_PAUSE && l->armed && l->ready_low) {
        link_schedule(l, 20);
    }
}

static void link_done(Link *l)
{
    if (l->in_cmd) {
        link_log(l, "from firmware", l->in_cmd, l->in_len, l->in);
        for (int i = 0; i < l->scripted; i++) {
            if (l->script[i].reply && l->script[i].after == l->in_cmd) {
                link_queue(l, i);
            }
        }
    }
    if (l->out) {
        link_log(l, "from block 0", l->out->cmd, l->out->len, l->out->data);
        l->head++;
    }
}

static void link_frame(Link *l)
{
    unsigned n = extract32(l->reg[0x44 / 4], 8, 9) + 1;
    uint32_t *tx = &l->reg[0x400 / 4], *rx = &l->reg[0x200 / 4];
    unsigned out_len = l->out ? l->out->len : 0, out_left, in_left, i;

    l->armed = false;
    switch (l->phase) {
    case LINK_HEADER:
        rx[0] = l->out ? l->out->cmd : 0;
        rx[1] = out_len;
        l->in_cmd = tx[0];
        l->in_len = tx[1];
        l->sum_out = rx[0] + rx[1];
        l->sum_in = tx[0] + tx[1];
        l->sent = 0;
        l->checked = false;
        l->phase = LINK_DATA;
        break;
    case LINK_DATA:
        out_left = l->sent < out_len ? out_len - l->sent : 0;
        in_left = l->sent < l->in_len ? l->in_len - l->sent : 0;
        for (i = 0; i < n; i++) {
            rx[i] = 0xFF;
            if (i < MIN(out_left, LINK_CHUNK)) {
                rx[i] = l->out->data[l->sent + i];
                l->sum_out += rx[i];
            } else if (i == out_left && !l->checked) {
                rx[i] = (uint8_t)~l->sum_out;
                l->checked = true;
            }
            if (i < MIN(in_left, LINK_CHUNK)) {
                l->in[l->sent + i] = tx[i];
                l->sum_in += tx[i];
            }
        }
        l->sent += LINK_CHUNK;
        if (out_left < LINK_CHUNK && in_left < LINK_CHUNK) {
            l->phase = LINK_STATUS;
        }
        break;
    case LINK_STATUS:
        if ((uint8_t)tx[0] != 0xFF) {
            link_done(l);
        } else {
            link_log(l, "refused", l->out ? l->out->cmd : 0, 0, NULL);
        }
        rx[0] = l->in_cmd;                                       /* an echo, as the firmware does; FF would mean failure */
        l->phase = LINK_END;
        break;
    default:
        return;
    }
    l->reg[0x4C / 4] = (uint8_t)~l->sum_out;
    l->reg[0x54 / 4] = (uint8_t)~l->sum_in;
    l->reg[0x2C / 4] |= 0x10;
    if (l->reg[0x20 / 4] & 0x10) {
        qemu_irq_raise(l->s->irq[SERIAL_IRQ]);
    }
    link_kick(l);
}

/* drop the request, and keep it low until the firmware's own time-outs have run */
static void link_abort(Link *l, const char *why)
{
    link_log(l, why, l->phase, 0, NULL);
    l->phase = LINK_PAUSE;
    qemu_irq_lower(l->request);
    link_schedule(l, 30000);
}

/* the firmware gives up after 4 ms without progress and waits for the request line to fall */
static void link_timeout(void *opaque)
{
    Link *l = opaque;

    if (l->phase != LINK_IDLE && l->phase != LINK_PAUSE) {
        link_abort(l, "timeout");
    }
}

static void link_tick(void *opaque)
{
    Link *l = opaque;

    timer_mod(l->watchdog, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + 12 * SCALE_MS);

    if (!l->started) {
        l->started = true;
        for (int i = 0; i < l->scripted; i++) {
            if (l->script[i].timer) {
                timer_mod(l->script[i].timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + l->script[i].ms * (int64_t)SCALE_MS);
            }
        }
        for (int i = 0; i < l->pokes; i++) {
            timer_mod(l->poke[i].timer, qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + l->poke[i].ms * (int64_t)SCALE_MS);
        }
        link_kick(l);
    } else if (l->phase == LINK_IDLE) {
        l->out = l->head != l->tail ? &l->script[l->queue[l->head % LINK_QUEUE]] : NULL;
        l->phase = LINK_HEADER;
        if (l->out) {
            release_message(l->s, l->out->cmd, l->out->data);
        }
        qemu_irq_raise(l->request);
        link_kick(l);
    } else if (l->phase == LINK_END || l->phase == LINK_PAUSE) {
        l->phase = LINK_IDLE;
        qemu_irq_lower(l->request);
        link_kick(l);
    } else if (l->armed && l->ready_low) {
        link_frame(l);
    }
}

static void link_ready(void *opaque, int n, int level)
{
    Link *l = opaque;

    l->ready_low = !level;
    link_kick(l);
}

static uint64_t link_read(void *opaque, hwaddr off, unsigned size)
{
    return ((Link *)opaque)->reg[off / 4];
}

static void link_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    Link *l = opaque;

    l->reg[off / 4] = value;
    if ((off == 0x20 && !(value & 0x10)) || (off == 0 && (value & 1))) {     /* interrupt off, or reset */
        l->reg[0x2C / 4] = 0;
        qemu_irq_lower(l->s->irq[SERIAL_IRQ]);
    }
    if (off == 4) {
        l->armed = value & 1;
        if (l->armed && !l->started && !timer_pending(l->timer)) {
            link_schedule(l, 100000);                            /* block 0 starts to talk 100 ms after the driver is up */
        }
        link_kick(l);
    }
}

static const MemoryRegionOps link_ops = {
    .read = link_read,
    .write = link_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

static void link_at(void *opaque)
{
    Message *m = opaque;
    Link *l = &D5300_MACHINE(qdev_get_machine())->link;

    link_queue(l, m - l->script);
    link_kick(l);
}

/*
 * The interrupt controller's end-of-interrupt register. The firmware ends interrupt 56 twice (seen in a trace). QEMU then drops the priority of the interrupt
 * that 56 had interrupted and ignores that one's own end, so that it stays active: if it was the system tick, nothing ran on (1 photo in 100).
 */
static MemTxResult eoi_read(void *opaque, hwaddr off, uint64_t *value, unsigned size, MemTxAttrs attrs)
{
    *value = 0;
    return MEMTX_OK;
}

static MemTxResult eoi_write(void *opaque, hwaddr off, uint64_t value, unsigned size, MemTxAttrs attrs)
{
    GICState *g = &((D5300State *)opaque)->mpcore.gic;
    unsigned irq = value & 0x3FF;

    if (irq < g->num_irq && current_cpu && g->irq_state[irq].active & (1 << current_cpu->cpu_index)) {
        return memory_region_dispatch_write(sysbus_mmio_get_region(SYS_BUS_DEVICE(g), 1), 0x10, value, MO_32 | MO_LE, attrs);
    }
    return MEMTX_OK;
}

static const MemoryRegionOps eoi_ops = {
    .read_with_attrs = eoi_read,
    .write_with_attrs = eoi_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 4, .max_access_size = 4 },
};

/* with trace=on, the other end of each PL022 port: logs what is sent and answers 0, as an open port does */
#define TYPE_D5300_SERIAL "d5300-serial"
OBJECT_DECLARE_SIMPLE_TYPE(SerialEnd, D5300_SERIAL)

struct SerialEnd {
    SSIPeripheral parent;
    int number;
};

static uint32_t serial_transfer(SSIPeripheral *dev, uint32_t value)
{
    D5300State *s = D5300_MACHINE(qdev_get_machine());

    if (s->log && s->front.exposure) {
        fprintf(s->log, "SERIAL %d %04x pc %08x\n", D5300_SERIAL(dev)->number, value, current_pc());
    }
    return 0;
}

static void serial_realize(SSIPeripheral *dev, Error **errp)
{
}

static void serial_class_init(ObjectClass *oc, void *data)
{
    SSIPeripheralClass *k = SSI_PERIPHERAL_CLASS(oc);

    k->realize = serial_realize;
    k->transfer = serial_transfer;
    k->cs_polarity = SSI_CS_NONE;
}

/* for experiments: watch=ADDRESS-LENGTH (hex) logs who reads and writes a part of memory, each place once */
static void watch_log(D5300State *s, const char *what, hwaddr off, unsigned size, uint64_t value)
{
    uint32_t pc = current_pc();
    uint64_t key = (uint64_t)pc << 32 | (off & 0xFFFFFF) << 4 | (*what == 'w') << 3 | (size & 7);

    if (s->log && off >= s->watch_from && off < s->watch_to && g_hash_table_add(s->watched, g_memdup2(&key, sizeof(key)))) {
        fprintf(s->log, "WATCH %s +%" HWADDR_PRIx " %u %" PRIx64 " pc %08x\n", what, off - s->watch_from, size, value, pc);
    }
}

static uint64_t watch_read(void *opaque, hwaddr off, unsigned size)
{
    D5300State *s = opaque;
    uint64_t v = ldn_le_p(s->watch_ptr + off, size);

    watch_log(s, "read", off, size, v);
    return v;
}

static void watch_write(void *opaque, hwaddr off, uint64_t value, unsigned size)
{
    D5300State *s = opaque;

    watch_log(s, "write", off, size, value);
    stn_le_p(s->watch_ptr + off, size, value);
}

static const MemoryRegionOps watch_ops = {
    .read = watch_read,
    .write = watch_write,
    .endianness = DEVICE_LITTLE_ENDIAN,
    .valid = { .min_access_size = 1, .max_access_size = 8, .unaligned = true },
    .impl = { .min_access_size = 1, .max_access_size = 8, .unaligned = true },
};

static void add_watch(D5300State *s)
{
    unsigned addr, size;

    if (sscanf(s->watch, "%x-%x", &addr, &size) != 2 || addr < RAM_BASE || addr - RAM_BASE + (uint64_t)size > RAM_SIZE) {
        error_report("d5300: watch=ADDRESS-LENGTH, both hexadecimal");
        exit(1);
    }
    s->watched = g_hash_table_new(g_int64_hash, g_int64_equal);
    s->watch_from = addr % 0x1000;                               /* whole pages only: QEMU stops with an assertion otherwise */
    s->watch_to = s->watch_from + size;
    addr -= s->watch_from;
    s->watch_ptr = memory_region_get_ram_ptr(MACHINE(s)->ram) + (addr - RAM_BASE);
    memory_region_init_io(&s->watch_mr, OBJECT(s), &watch_ops, s, "d5300.watch", ROUND_UP(s->watch_to, 0x1000));
    memory_region_add_subregion_overlap(get_system_memory(), addr, &s->watch_mr, 10);
}

static void link_poke(void *opaque)
{
    Poke *p = opaque;
    D5300State *s = D5300_MACHINE(qdev_get_machine());
    uint8_t was[sizeof(p->data)];

    address_space_read(&address_space_memory, p->addr, MEMTXATTRS_UNSPECIFIED, was, p->len);
    address_space_write(&address_space_memory, p->addr, MEMTXATTRS_UNSPECIFIED, p->data, p->len);
    if (s->log) {
        fprintf(s->log, "POKE %08x", p->addr);
        for (int i = 0; i < p->len; i++) {
            fprintf(s->log, " %02x>%02x", was[i], p->data[i]);
        }
        fputc('\n', s->log);
    }
}

/*
 * Lines "start CMD HEX", "at MILLISECONDS CMD HEX" (decimal, after the first message) or "after FIRMWARE-CMD CMD HEX"; and for experiments
 * "poke MILLISECONDS ADDRESS HEX", which writes to memory without the firmware taking part.
 */
static void load_link(D5300State *s)
{
    Link *l = &s->link;
    char line[1024], hex[600];
    FILE *f = fopen(s->link_script, "r");

    if (!f) {
        error_report("d5300: cannot open %s", s->link_script);
        exit(1);
    }
    while (l->scripted < LINK_QUEUE && fgets(line, sizeof(line), f)) {
        Message *m = &l->script[l->scripted];
        unsigned cmd, after = 0, byte;

        hex[0] = 0;
        if (sscanf(line, "poke %u %x %599s", &m->ms, &cmd, hex) == 3 && l->pokes < LINK_QUEUE) {
            Poke *p = &l->poke[l->pokes++];

            p->addr = cmd;
            while (p->len < sizeof(p->data) && sscanf(hex + 2 * p->len, "%2x", &byte) == 1) {
                p->data[p->len++] = byte;
            }
            p->ms = m->ms;
            p->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, link_poke, p);
            continue;
        }
        if (sscanf(line, "after %x %x %599s", &after, &cmd, hex) >= 2) {
            m->reply = true;
        } else if (sscanf(line, "at %u %x %599s", &m->ms, &cmd, hex) >= 2) {
            m->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, link_at, m);
        } else if (sscanf(line, "start %x %599s", &cmd, hex) < 1) {
            continue;
        }
        m->cmd = cmd;
        m->after = after;
        while (m->len < sizeof(m->data) && sscanf(hex + 2 * m->len, "%2x", &byte) == 1) {
            m->data[m->len++] = byte;
        }
        if (!m->reply && !m->timer) {
            link_queue(l, l->scripted);
        }
        l->scripted++;
    }
    fclose(f);
}

static void add_gpio_and_link(D5300State *s)
{
    Link *l = &s->link;

    for (int i = 0; i < NUM_PORT; i++) {
        s->port[i] = sysbus_create_simple("pl061", GPIO_BASE + 0x1000 * (i + 1), s->irq[GPIO_IRQ + i]);
    }
    if (!s->link_script) {
        return;
    }
    load_link(s);
    l->s = s;
    l->timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, link_tick, l);
    l->watchdog = timer_new_ns(QEMU_CLOCK_VIRTUAL, link_timeout, l);
    l->request = qdev_get_gpio_in(s->port[0xD], 7);
    qdev_connect_gpio_out(s->port[0x14], 1, qemu_allocate_irq(link_ready, l, 0));
    memory_region_init_io(&l->mr, OBJECT(s), &link_ops, l, "d5300.link", 0x1000);
    memory_region_add_subregion(get_system_memory(), SERIAL_BASE, &l->mr);
}

static void add_dma(D5300State *s)
{
    DeviceState *dev = qdev_new("pl330"), *any = qdev_new(TYPE_OR_IRQ);

    object_property_set_int(OBJECT(any), "num-lines", NUM_DMA_EVENT, &error_fatal);
    qdev_realize_and_unref(any, NULL, &error_fatal);
    qdev_connect_gpio_out(any, 0, s->irq[DMA_IRQ]);
    object_property_set_link(OBJECT(dev), "memory", OBJECT(get_system_memory()), &error_fatal);
    qdev_prop_set_uint8(dev, "num_events", NUM_DMA_EVENT);
    sysbus_realize_and_unref(SYS_BUS_DEVICE(dev), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(dev), 0, DMA_BASE);
    sysbus_connect_irq(SYS_BUS_DEVICE(dev), 0, s->irq[DMA_IRQ + 1]);
    for (int i = 0; i < NUM_DMA_EVENT; i++) {
        sysbus_connect_irq(SYS_BUS_DEVICE(dev), i + 1, qdev_get_gpio_in(any, i));
    }
}

static void add_window(D5300State *s, MemoryRegion *mr, Window *w, const char *name, hwaddr base, uint64_t size, int priority)
{
    w->s = s;
    w->base = base;
    memory_region_init_io(mr, OBJECT(s), &io_ops, w, name, size);
    memory_region_add_subregion_overlap(get_system_memory(), base, mr, priority);
}

static void load_answers(D5300State *s)
{
    char line[256];
    FILE *f = fopen(s->answers, "r");

    if (!f) {
        error_report("d5300: cannot open %s", s->answers);
        exit(1);
    }
    while (fgets(line, sizeof(line), f)) {
        unsigned addr, or_mask, and_mask = UINT32_MAX;

        if (line[0] != '#' && sscanf(line, "%x %x %x", &addr, &or_mask, &and_mask) >= 2) {
            Reg *r = reg_at(s, addr);

            r->or_mask = or_mask;
            r->and_mask = and_mask;
            r->answered = true;
        }
    }
    fclose(f);
}

static void d5300_cpu_reset(void *opaque)
{
    D5300State *s = opaque;

    for (int i = 0; i < NUM_CPU; i++) {          /* both cores start at the same vector, and the code tells them apart by MPIDR */
        cpu_reset(CPU(s->cpu[i]));
        cpu_set_pc(CPU(s->cpu[i]), MAIN_BASE);
    }
    qemu_irq_raise(qdev_get_gpio_in(s->port[0xD], 3));           /* at rest, see d5300-capture.c.inc */
    qemu_set_irq(qdev_get_gpio_in(s->port[9], 6), !s->usb);      /* low: a USB cable is in (code: CUsbPlugCycle; emulated) */
}

static void d5300_init(MachineState *machine)
{
    D5300State *s = D5300_MACHINE(machine);
    MemoryRegion *sys = get_system_memory();
    DeviceState *mp;

    s->layer_trace = getenv("D5300_LAYERS") != NULL;
    s->regs = g_hash_table_new(g_direct_hash, g_direct_equal);
    if (s->iolog) {
        s->log = fopen(s->iolog, "w");
        if (s->log) {
            setvbuf(s->log, NULL, _IOLBF, 0);
        }
    }
    memory_region_add_subregion(sys, RAM_BASE, machine->ram);
    add_nor(s);
    memory_region_init_alias(&s->low, NULL, "d5300.vectors", &s->flash, MAIN_BASE - FLASH_BASE, 64 * KiB);
    memory_region_add_subregion(sys, 0, &s->low);

    for (int i = 0; i < NUM_CPU; i++) {
        s->cpu[i] = ARM_CPU(object_new(machine->cpu_type));
        object_property_set_int(OBJECT(s->cpu[i]), "reset-cbar", PRIVATE_BASE, &error_fatal);
        qdev_realize(DEVICE(s->cpu[i]), NULL, &error_fatal);
    }

    object_initialize_child(OBJECT(s), "mpcore", &s->mpcore, TYPE_A9MPCORE_PRIV);
    mp = DEVICE(&s->mpcore);
    qdev_prop_set_uint32(mp, "num-cpu", NUM_CPU);
    qdev_prop_set_uint32(mp, "num-irq", NUM_IRQ);
    sysbus_realize(SYS_BUS_DEVICE(mp), &error_fatal);
    sysbus_mmio_map(SYS_BUS_DEVICE(mp), 0, PRIVATE_BASE);
    for (int i = 0; i < NUM_CPU; i++) {
        sysbus_connect_irq(SYS_BUS_DEVICE(mp), i, qdev_get_gpio_in(DEVICE(s->cpu[i]), ARM_CPU_IRQ));
        sysbus_connect_irq(SYS_BUS_DEVICE(mp), i + NUM_CPU, qdev_get_gpio_in(DEVICE(s->cpu[i]), ARM_CPU_FIQ));
    }

    for (int i = 32; i < NUM_IRQ; i++) {
        s->irq[i] = qdev_get_gpio_in(mp, i - 32);
    }
    memory_region_init_io(&s->timers, OBJECT(s), &timer_ops, s, "d5300.timers", 0x1000);
    memory_region_add_subregion(sys, TIMER_BASE, &s->timers);
    for (int i = 0; i < NUM_TIMER; i++) {
        s->channel[i].s = s;
        s->channel[i].index = i;
        s->channel[i].timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, channel_expired, &s->channel[i]);
    }

    memory_region_init_io(&s->adc, OBJECT(s), &adc_ops, s, "d5300.adc", 0x2000);
    memory_region_add_subregion(sys, ADC_BASE, &s->adc);
    add_gpio_and_link(s);
    add_displays(s);
    add_card_slot(s);
    add_jpeg(s);
    add_warp(s);
    add_colour(s);
    add_capture(s);
    add_dma(s);
    add_dsp(s);
    add_raw(s);
    s->gpu_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, gpu_done, s);
    memory_region_init_io(&s->gpu, OBJECT(s), &gpu_ops, s, "d5300.gpu", 0x1000);
    memory_region_add_subregion(sys, GPU_BASE, &s->gpu);
    add_window(s, &s->io, &s->win, "d5300.io", IO_BASE, IO_SIZE, -10);
    add_window(s, &s->io2, &s->win2, "d5300.io2", IO2_BASE, IO2_SIZE, -10);
    /* the firmware uses the SCU filtering registers as a mailbox between the two cores */
    add_window(s, &s->scu_mail, &s->mail, "d5300.scu-mail", PRIVATE_BASE + 0x40, 8, 10);
    memory_region_init_io(&s->eoi, OBJECT(s), &eoi_ops, s, "d5300.eoi", 4);
    memory_region_add_subregion_overlap(get_system_memory(), PRIVATE_BASE + 0x110, &s->eoi, 10);

    for (int i = 0; i < ARRAY_SIZE(ready_bits); i++) {
        Reg *r = reg_at(s, ready_bits[i].addr);

        r->or_mask = ready_bits[i].ready;
        r->answered = true;
    }
    for (int i = 0; i < NUM_SSP; i++) {                                  /* nothing is connected: they read 0 */
        DeviceState *port = sysbus_create_simple("pl022", SSP_BASE + 0x1000 * i, NULL);

        if (s->trace) {
            DeviceState *end = qdev_new(TYPE_D5300_SERIAL);

            D5300_SERIAL(end)->number = i;
            ssi_realize_and_unref(end, (SSIBus *)qdev_get_child_bus(port, "ssi"), &error_fatal);
        }
    }
    if (s->answers) {
        load_answers(s);
    }
    load_flash(s, s->main_image, MAIN_BASE - FLASH_BASE);
    if (s->loader) {
        load_flash(s, s->loader, 0);
    }
    if (s->edits) {
        apply_edits(s);
    }
    if (s->vg_socket) {
        add_vg(s);
    }
    if (s->watch) {
        add_watch(s);
    }
    qemu_register_reset(d5300_cpu_reset, s);
}

#define STRING_PROPERTY(field) \
    static char *get_##field(Object *o, Error **errp) { return g_strdup(D5300_MACHINE(o)->field); } \
    static void set_##field(Object *o, const char *v, Error **errp) \
    { g_free(D5300_MACHINE(o)->field); D5300_MACHINE(o)->field = g_strdup(v); }
STRING_PROPERTY(main_image)
STRING_PROPERTY(loader)
STRING_PROPERTY(answers)
STRING_PROPERTY(iolog)
STRING_PROPERTY(link_script)
STRING_PROPERTY(nor_file)
STRING_PROPERTY(edits)
STRING_PROPERTY(vg_socket)
STRING_PROPERTY(screen)
STRING_PROPERTY(sensor)
STRING_PROPERTY(watch)

static bool get_guess(Object *o, Error **errp) { return D5300_MACHINE(o)->guess; }
static void set_guess(Object *o, bool v, Error **errp) { D5300_MACHINE(o)->guess = v; }
static bool get_usb(Object *o, Error **errp) { return D5300_MACHINE(o)->usb; }
static void set_usb(Object *o, bool v, Error **errp) { D5300_MACHINE(o)->usb = v; }

static bool get_trace(Object *o, Error **errp) { return D5300_MACHINE(o)->trace; }
static void set_trace(Object *o, bool v, Error **errp) { D5300_MACHINE(o)->trace = v; }

static const TypeInfo d5300_serial_type = {
    .name = TYPE_D5300_SERIAL,
    .parent = TYPE_SSI_PERIPHERAL,
    .instance_size = sizeof(SerialEnd),
    .class_init = serial_class_init,
};

static void d5300_class_init(ObjectClass *oc, void *data)
{
    MachineClass *mc = MACHINE_CLASS(oc);

    mc->desc = "Nikon D5300 firmware research machine (Cortex-A9)";
    mc->init = d5300_init;
    mc->min_cpus = mc->max_cpus = mc->default_cpus = NUM_CPU;
    mc->default_cpu_type = ARM_CPU_TYPE_NAME("cortex-a9");
    mc->default_ram_size = RAM_SIZE;
    mc->default_ram_id = "d5300.ram";
    mc->ignore_memory_transaction_failures = false;
    object_class_property_add_str(oc, "main", get_main_image, set_main_image);
    object_class_property_add_str(oc, "loader", get_loader, set_loader);
    object_class_property_add_str(oc, "answers", get_answers, set_answers);
    object_class_property_add_str(oc, "iolog", get_iolog, set_iolog);
    object_class_property_add_str(oc, "link", get_link_script, set_link_script);
    object_class_property_add_str(oc, "nor", get_nor_file, set_nor_file);
    object_class_property_add_str(oc, "edits", get_edits, set_edits);
    object_class_property_add_str(oc, "vg", get_vg_socket, set_vg_socket);
    object_class_property_add_str(oc, "screen", get_screen, set_screen);
    object_class_property_add_str(oc, "sensor", get_sensor, set_sensor);
    object_class_property_add_str(oc, "watch", get_watch, set_watch);
    object_class_property_add_bool(oc, "guess", get_guess, set_guess);
    object_class_property_add_bool(oc, "usb-cable", get_usb, set_usb);
    object_class_property_add_bool(oc, "trace", get_trace, set_trace);
}

static const TypeInfo d5300_type = {
    .name = TYPE_D5300_MACHINE,
    .parent = TYPE_MACHINE,
    .instance_size = sizeof(D5300State),
    .class_init = d5300_class_init,
};

static void d5300_register(void)
{
    type_register_static(&d5300_type);
    type_register_static(&d5300_serial_type);
}

type_init(d5300_register)
