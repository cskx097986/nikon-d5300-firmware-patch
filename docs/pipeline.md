# What a Nikon D5300 does to a RAW frame before it writes it

## Introduction

A RAW file is supposed to be what the sensor measured. On Nikon cameras it is not quite that. Astrophotographers have known for years about the "star eater", about black levels that are cut off, and about concentric rings that appear in stacked and stretched images. Mark Shelley's pages on the [hardcoded correction](https://www.markshelley.co.uk/Astronomy/NikonConcentricRings/nikon_hardcoded_correction.html) and on [how a shading correction makes rings](https://www.markshelley.co.uk/Astronomy/NikonConcentricRings/nikon_ring_generation.html) explain the rings from the outside, by measuring photos.

This page describes the same processing from the inside, for one camera: a Nikon D5300 with firmware C 1.03. It lists every step that changes the numbers between the sensor and the NEF file, in the order they happen, with the formula for each where it is known. The aim is that someone working on another Nikon body can recognise the same steps there, in photos or in firmware, without repeating all of this work.

The findings come from three sources, and they are marked where it matters:

- **Photos.** More than a hundred dark frames, flats and ordinary pictures from one camera, measured pixel by pixel.
- **The firmware.** Nikon's code was read, and large parts of it were run on a PC in an emulator to see which numbers it sends to the image hardware.
- **A patched camera.** A test firmware with a menu switch for the corrections has been flashed and photographed with the switch off and on. The section [Switching it off](#switching-it-off) shows the result.

Everything here is from one camera body. The structure will be the same on every D5300; the calibration numbers will differ a little from body to body.

## The short answer

The frame goes through about a dozen steps. They sit in two places:

1. **A hardware "front end"** that the data pass through while they are read from the sensor. It subtracts black, multiplies each pixel by a number that depends on its position and colour, multiplies by several gains, cuts off everything below a floor, and replaces a list of known bad pixels. The firmware loads about 130 settings into this hardware before every exposure, from a calibration table stored in the camera.
2. **A "back end"** of small programs that work on the finished frame in memory: more bad-pixel replacement, and from 1/4 s the outlier filter known as the star eater.

Four of these steps matter for astrophotography:

| Step | What it does | Can it be undone afterwards? |
|---|---|---|
| Floor | nothing below 592 is recorded, with black at 600 | no |
| Star eater | from 1/4 s, a pixel that stands out from its neighbours is pulled back | no |
| Bad-pixel replacement | about 2,000 listed pixels are overwritten with neighbours | no |
| Colour-shading curves and near-unity gains | multiply and round, and the rounding makes rings | yes, if the function is known |

None of them has a menu setting, and there is no single hidden switch for all of them. Each can be neutralised separately, either by clearing a flag that the firmware sets for each photo or by giving the hardware numbers that mean "do nothing".

![The steps between the sensor and the file](img/pipeline.svg)

## A few terms

- **Code**: the whole number stored for one pixel. A 14-bit file holds codes from 0 to 16,383.
- **Black**: the code that means "no light". On this camera it is 600 in a 14-bit file and 150 in a 12-bit file. Noise makes dark pixels scatter on both sides of it.
- **Sites**: the sensor has a repeating 2 × 2 colour pattern. Its four positions are called R, G1 (the green next to red), G2 (the green next to blue) and B here. The hardware treats the four separately.
- **Calibration table**: about 129 kB of numbers that Nikon stores in each camera at the factory. A default copy is also inside the firmware file, and it predicts this camera's photos closely.
- **Exit pupil code**: a number the lens reports, 2048 divided by the exit pupil distance in millimetres. Together with the aperture it tells the camera at what angles light arrives at the sensor.

## The steps in order

### 1. The sensor: analogue gain and digitisation

Up to about ISO 2260 a higher ISO means real amplification on the sensor before digitisation. Above that the amplification stays the same and the camera multiplies the numbers instead (step 4). From ISO 6400 the sensor itself delivers only every second code.

For astrophotography this gives a simple rule on this camera: nothing is gained above about ISO 2000.

### 2. Black clamp

The sensor has rows and columns that are covered by a mask and never see light. The front end measures their level and subtracts it from the picture, then adds a constant so that black lands on 600:

$$\text{picture} = \text{raw} - f \times \text{masked reference} + \text{constant}$$

with *f* = 1 for photos. In the photos its only visible trace is that black shifts by one code up or down in bands of rows near the top of the frame. This is the step that the "True Dark Current" patches for the D5100 and D7000 changed. It has been studied here but not changed.

### 3. Colour-shading curves: the source of the rings

Light that reaches the corners of a sensor at a steep angle is recorded with slightly different colour than light in the centre. Nikon corrects this in the front end, before the RAW file exists.

The hardware holds **six curves**. Each is a polynomial in the pixel's position with nine coefficients and a constant, in fixed-point numbers where 16,384 means 1. The camera has several sets of them and picks one by:

- aperture, in three ranges: wider than f/2, f/2 to f/5.6, and f/5.7 or narrower;
- exit pupil code, in three groups: 34 and above, 20 to 33, below 20.

A lens without electronic contacts, which includes a telescope, gets the "below 20" set at the "f/2 to f/5.6" setting.

Four of the six curves are **multipliers**, one per site:

$$\text{out} = \operatorname{round}\big((\text{in} - \text{black}) \times P(x, y)\big)$$

The other two are **cross terms**. They add a small fraction of the neighbouring red pixel to G1 and of the neighbouring blue pixel to G2, a fraction of a percent. Measured with a pure red and a pure blue screen at f/3.5, they are about +0.26 % of red and −0.38 % of blue; from f/5.7 both are zero. Their purpose is visible in the same frames: without them the two greens differ by 0.3 to 0.4 % of the neighbouring colour, and with them the difference is under 0.1 %.

On this camera only the blue multiplier is strong enough to see. Measured in flats, it is a pure function of the distance *r* from the centre of the frame, in pixels:

$$P_{\text{blue}} = 1 - \frac{r^2}{A}$$

| Lens setting | *A* | Dimming in the corner |
|---|---|---|
| f/2 to f/5.6, exit pupil code 20 to 33 | 1.907 × 10⁹ | 0.69 % |
| f/5.7 and narrower, any lens with contacts | 9.535 × 10⁸ | 1.37 % |
| f/2 to f/5.6, exit pupil code 34 and above | 9.535 × 10⁸ by the table; not photographed | 1.37 % |
| exit pupil code below 20 at f/5.6 and wider, or no contacts | no ring found | |
| wider than f/2 | not known | |

It is centred on the frame within about two pixels and is round to within 0.2 %.

**Why this makes rings.** The multiplication itself is harmless. The damage is done by rounding the result back to a whole number. For a blue pixel with code *c* above black:

$$\text{out} = c - \operatorname{round}\!\left(\frac{c\,r^2}{A}\right)$$

The second term is a whole number, so it changes in steps of one. A step happens wherever

$$c \times r^2 = A \times (j - 0.48), \qquad j = 1, 2, 3, \dots$$

Take a blue sky level of 200 codes above black at f/8. The first step is at a radius of 1,570 pixels and the second at 2,690. Inside the first ring blue is recorded as it came from the sensor; between the first and second ring it is one code lower; beyond the second, two codes lower. One code out of 200 is 0.5 %, which is easily visible once frames are stacked and stretched.

Noise does not hide these steps. The rounding error does not change from one code to the next; it changes over hundreds of codes of level, so averaging many noisy pixels gives the same step.

The picture below is from a single evenly lit frame taken with stock processing. A smooth multiple of green was subtracted from blue and the result was averaged over small areas, so that differences of a fraction of a code show. On the left the frame as recorded. On the right the same frame after the rounded-away codes were added back in software with the formula above.

![Rings in a real flat, and the same frame after the steps were put back](img/rings-flat.png)

*Left: one flat at f/8, ISO 200, blue about 160 to 250 codes above black, stock processing. Grey scale ±0.9 code. Right: the same data after software repair. The repair is a calculation on the file, not a firmware fix.*

The same data as a profile from the centre outwards, with the prediction from the formula. The prediction uses only the brightness of the frame and the value of *A* from the table:

![Measured and predicted steps along the radius](img/rings-profile.svg)

The steps are where the formula puts them, at 1,444 and 2,683 pixels for this frame's brightness. The slow drift near the centre and in the far corners is a limit of the smooth model used for the blue-to-green ratio; it is the same in both panels.

No such step was found in red or green on this camera.

### 4. Gains

After the curves, each site is multiplied by three gains. They are fixed-point numbers where 4,096 means 1.

| Gain | Values on this camera | Chosen by |
|---|---|---|
| The camera's own colour balance | red × 1.1462, blue × 1.1936, green × 1 | fixed for this body |
| Aperture | at f/3.5: red × 1.0071, green × 1.0015, blue × 0.9944; green is 1 from f/4.5; all are 1 from f/5.7 and without lens contacts | aperture, 17 rows |
| ISO | 1 up to ISO 2000, then rising from × 1.06 at ISO 2500; doubled again at ISO 12,800 and 25,600 | ISO |

In the photos the three act as one multiplication *G* with one rounding:

$$\text{file} = 600 + \operatorname{round}\big(G \times (c - 600)\big)$$

This has two different effects.

**Combs.** With *G* = 1.146, roughly every seventh code can never occur. A histogram of red or blue has regular gaps; green has none.

![Counts per code for red, green and blue](img/gain-comb.svg)

These gaps look alarming and do little harm. No two input values share an output value, so the gain can be undone exactly, and with a gap every five to seven codes the rounding averages out in the noise.

**Steps from gains close to 1.** Green × 1.0015 at f/3.5 is different. It shifts the level by one code only every 683 codes. Between those points the recorded level is up to half a code off, and that error changes too slowly for noise to average it away. In a frame that is darker in the corners, each of those points becomes a ring, just as in step 3. On this camera this is the second source of rings, it affects green, and it applies only to lenses with contacts at apertures wider than f/4.5.

### 5. The floor

After the gains, the front end cuts off everything below a fixed code:

| ISO | Lowest code in the file |
|---|---|
| up to 5000 | 592 |
| 6400 | 584 |
| 12,800 | 572 |
| 25,600 | 544 |

With black at 600, a floor at 592 leaves room for only 8 codes of noise below black. At ISO 800 the noise is wider than that even at short exposures.

![Histogram of a dark frame with and without the floor](img/floor.svg)

In this pair of dark frames at 1/4 s and ISO 800, stock processing piles 8.9 % of the green pixels onto code 592. With the floor moved out of the way, 7 % of the pixels have values below 592 that are now recorded. In stock 240 s darks at ISO 800, more than half of the green and blue pixels sit on the floor.

A cut like this cannot be undone. It raises the average of every dark frame and of the faint parts of every light frame, by an amount that depends on the noise. Dark subtraction then removes the wrong amount.

The calibration table contains one further floor value that the camera never selects at any ISO: 372. That value is what the patch described below uses.

### 6. Bad-pixel replacement

Three separate mechanisms overwrite pixels:

| Mechanism | Where | What the pixel becomes |
|---|---|---|
| Listed pixels | front end | the mean of its left and right neighbours of the same colour |
| Mapped pixels | back end | a copy of the pixel two to the left or two to the right |
| Clusters | back end | interpolated, for at most 10 places |

The lists are stored in the camera and are chosen by ISO, exposure time and temperature; one of them held 1,973 pixels on this camera. A service routine for pixel mapping rewrites these lists.

In files with lossy compression the back end also copies the first and last column of the picture from two columns further in.

### 7. The star eater

From an exposure time of 1/4 s, and at any exposure time above ISO 12,800, the back end runs an outlier filter over the whole frame. Measured on 240 million pixels of dark frames, its rule is:

> Let *M* and *m* be the largest and smallest of the neighbouring pixels of the same colour: the 8 nearest for red and blue, 12 for green. A pixel above *M* + (*M* − *m*) becomes *M*. A pixel below *m* − (*M* − *m*) becomes *m*.

![How far a pixel may stand above its neighbours](img/star-eater.svg)

The horizontal axis is how far a pixel stands above its brightest neighbour, in units of the spread of its neighbours. With stock processing the distribution stops at 1. With the filter off it continues; in this dark frame 0.3 % of the blue pixels lie beyond the limit, from noise alone.

Two points are worth knowing:

- The limit depends only on the local spread, not on the brightness of the sky. The filter therefore acts on faint stars against any background, not only near black.
- It is a single job with a single on/off flag for each photo. Nikon's own name for the flag is "FilterNr". One of its values means "only together with long-exposure noise reduction".

### 8. Compression

The D5300's menu offers only lossy compression, which stores bright values in coarser steps. The firmware also contains working lossless and uncompressed writers; the patch in this repository ([patch.md](patch.md)) adds a menu for them. All measurements on this page are from lossless or uncompressed 14-bit files.

## Where the numbers come from

Before every exposure the firmware runs one set-up routine. It looks at ISO, exposure time, temperature, aperture and exit pupil code, picks rows from the calibration table, and writes about 130 values into the front end. During the read-out itself it writes nothing more to the image settings.

That one fact decides where a patch has to act. It must act after this routine has finished, and before the hardware is told to use the new values. The Nikon Z6 astro firmware, an earlier attempt at the same goal, changed an earlier pass that the camera reprograms before read-out, and independent tests found its rings unchanged.

Two more observations helped:

- **The camera has neutral values.** When a D5300 develops a RAW file in the camera (the Retouch menu), it sends the saved data through the same front end with every gain at 1, no curves and no floor. Nikon's own code shows what "do nothing" looks like for this hardware.
- **Each operating mode has a master word** that enables groups of front-end functions. Stills and live view differ in two bits of it. What those two bits control is not yet proven; no build that clears them has been tested on a camera.

## Switching it off

The patch in this repository ([patch.md](patch.md)) adds one item to the camera's Custom Setting menu. When it is on, each photo is treated as follows.

| Step | Method | State on a real camera |
|---|---|---|
| Star eater | the per-photo flag is set to "only with long-exposure NR" | **works**: off at 1/4 s and 30 s |
| Listed and mapped pixels | the per-photo flag is cleared | **works** |
| Floor | the unused table value is loaded: 372 instead of 592 | **works**: values below 592 are recorded, down to 382 at ISO 800 in the test darks; the floor itself is set to 372 |
| Colour-shading curves | all coefficients 0, multipliers exactly 1, cross terms exactly 0 | **works** in the second build: no blue ring at f/8; at f/3.5, where the ring is weaker, its trace in the profile falls from +0.61 to −0.04. The first build was faulty at f/5.6 and wider, see below |
| Aperture gains | set to exactly 1 | **works**: green is exactly 1 at f/3.5 |
| Camera's red and blue gains, ISO gain | left alone, because they make no rings below ISO 2000 and keep colours as stock | |
| Black clamp | left alone | |

Here is the same evenly lit frame taken twice with the patched camera, at f/8 and ISO 200, once with the switch off and once with it on. Nothing was repaired in software.

![The same flat with the switch off and on](img/rings-patch.png)

*Left: switch off, stock processing. Right: switch on. Blue minus a smooth multiple of green; grey scale ±0.9 code.*

![Profiles of the two frames](img/rings-patch-profile.svg)

With the switch off, the steps are at 1,461 and 2,691 pixels, where the formula puts them. With it on there is no step. At f/3.5 the weaker ring behaves the same way in the profile, though the stricter line count cannot decide there. With a lens without contacts there is no ring in either position. At 130 mm (exit pupil code 19) there is none at f/5.6, and at f/8 there is the same ring as at 18 mm, as the table in step 3 says.

**One side effect was not expected.** With the switch on, dark current stays in the file. A 30 s dark at ISO 800 has its black at about 625 instead of 600, and a 240 s dark at about 1,100. Stock keeps it at 600 whatever the exposure. The patch sets a small group of front-end values to zero that stock switches on at 1/4 s; that group is most likely the weight of a dark-level subtraction for long exposures. In effect the patched camera now behaves like the "True Dark Current" patches for older bodies, so dark frames must match the light frames in exposure time, ISO and temperature.

The cross terms are bypassed as well, so the small real difference between the two greens stays in the file (0.3 to 0.4 % of the neighbouring colour). RAW converters balance the two greens routinely.

### A lesson: the sign bit

The first build set each curve's constant to "1" for the multipliers and "0" for the cross terms, and left alone a neighbouring setting that looked like a scale factor. Pictures at f/8 were normal. Pictures at f/5.6 and wider came out violet.

The cause is that the constant is a 17-bit signed number, and its sign bit is stored in that neighbouring setting. For apertures wider than f/5.7 Nikon's value for the blue cross term is slightly negative, so the sign bit is set. Writing 0 into the constant and leaving the sign bit made the hardware read −4. Every G2 pixel then had four times its blue neighbour subtracted from it.

![G2 follows blue in the faulty build](img/sign-bit-fault.svg)

The emulator could not catch this, because its model of the hardware was written from the same misunderstanding. Two rules came out of it that apply to any camera:

- A "neutral" value is only safe if it is a state the manufacturer's own code also loads. Here that state is what the camera uses from f/5.7.
- Emulation shows what the firmware writes. Only a photo shows what the hardware does with it.

## Can existing files be repaired?

| Step | Repair in software |
|---|---|
| Rings from the blue curve | yes, by adding back ⌊*c* × *r*² / *A* + 0.48⌋ to each blue pixel, with *A* for the lens setting, before undoing blue's gain |
| Gains | yes, exactly, as long as the gain is 1 or more |
| Floor, star eater, replaced pixels | no, because the measured values are gone |

The ring repair needs *A*, which is not written in the file. On this camera it takes only the two values in the table of step 3, so the aperture and the lens in the EXIF data are enough.

## Looking for the same steps in another camera

Without touching firmware, four tests on lossless or uncompressed files show which steps a camera has. `tools/rawcheck.py` in this repository runs all of them on D5300 files; the methods carry over.

| Test | Frames needed | Sign |
|---|---|---|
| Floor | long dark frames | the lowest code is the same in every frame, with a pile of pixels on it |
| Gains | any well-filled frame | regular empty codes in the histogram of one colour; their spacing gives the gain to five digits |
| Star eater | dark frames at 1/8 s and at 1 s | count pixels above 2*M* − *m*: thousands per million when it is off, almost none when it is on |
| Rings | a flat with blue or red only 100 to 300 codes above black | along curves where code × *r*² is constant, one code is twice as common; or steps in the radial profile of one colour against green |

For people who read firmware, these are the things that located each step here and that are likely to exist in related bodies:

- The driver for the front end names its source file in its error messages (`PreProcessDriver.cpp`).
- The mode words for stills, live view and in-camera RAW development are `0x1E8F`, `0x1E07` and `0x1205`. The D7200's firmware uses the same three values.
- The exit pupil limits 15, 20, 24, 30 and 34 that select the curves are the same on the Nikon Z6.
- Each curve is ten 32-bit settings followed by one more that holds scale fields and, in its lowest bit, the sign of the constant.
- Gains are 4,096 for 1; curve constants are 16,384 for 1; the floor is a small negative number in units of 4 codes.
- The default calibration table is inside the firmware file, so its values can be compared with photos before anything is changed.

## What is not known

- What the two extra mode bits of stills control. The small block of front-end settings that changes at 1/4 s and 8 s is probably the weight of a dark-level subtraction (see above); what changes at 8 s is not known.
- Which of the six curves belongs to which green site, and the exact meaning of the scale fields.
- Why, on a ring line, the doubled code is nearly twice as common at low levels but only 1.1 to 1.4 times as common above about 250 codes.
- The sensor's own behaviour before the front end.
- Why the measured cross terms are larger than the constants in the calibration table.
- Lenses faster than f/2, and ISO 2500 and above with the patch.

## Sources and limits

All measurements are from one D5300, whose sensor filter has been modified, at ISO 200 to 25,600 and mostly at ISO 200 and 800. The figures were computed from that camera's lossless 14-bit frames. Addresses and bytes are in [firmware.md](firmware.md); the patch and its test records are in [patch.md](patch.md).

Earlier work this builds on: Mark Shelley's analysis of the rings, the NikonHacker patches for the D5100 and D7000, and [sedirk's Z6 astro firmware](https://github.com/sedirk/nikon-z-astro-firmware).
