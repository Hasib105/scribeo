# Characters

A character is a folder under `animative/characters/<name>/`: the generated sheets in `sources/`,
a `reference.png` of the base figure, and a hand-written `rig.json`. `uv run animate.py cut <name>`
turns it into parts. `uv run animate.py sheet <name>` writes a model sheet (in
`.cache/animative/characters/<name>/index.html`) that composes every pose with every feeling live,
lip-syncs a typed line, and lists what the rig cannot do yet. Open it after every change.

## Hasib, the bundled host

36 poses (12 talking gestures, 12 actions, 12 combat), 12 eye pieces, 14 noses, 44 mouths (the
`stache-` set carries the moustache and sits on the beard line), 6 beards (unused), 12 named
feelings and 10 mouth shapes for speech. One combat pose (`look-back`) faces away and never gets a
face. Single-frame poses are animated with squash and stretch. A walk cycle, side views, a plain
blink and a moustache frown would each need a new sheet.

## Making a new character

Hojayfa made Hasib in two steps with an image model's create-image tool.

**1. The base figure**, from a photo of the person:

> create a 2d chibi figure with plain white bg of this (attached an image of him)

**2. The sprite sheets**, with the base figure attached:

> create a 4x4 character grid / sprite sheet for this character to make animated explainer video,
> multiple poses, same perspective, keep the face without eyes and mouth and dedicate the last row
> grid for various eye and mouth combos to animate talking, emotion and so on. just use zoom and
> pan to make it dynamic, transparent background. pair mustache with lips to avoid complication,
> only beard stays at face. and maintain same perspective / camera angle for all pieces.

Repeat step 2 for more poses (gestures, actions, a themed set like combat). Ask for noses and for
more mouths in a parts row when a sheet comes back without them. Keep every sheet at the same
scale and camera angle, or parts will not line up.

**3. The rig.** Copy `animative/characters/hasib/rig.json` and edit it:

- `sources`: the sheet files.
- `groups`: one per block of pieces. Each has `kind` (`pose`, `eye`, `nose`, `mouth`, `beard`),
  `source`, `box` (`[x0, y0, x1, y1]` pixels on that sheet), `rows`, `items` (labels in reading
  order) and optional `min_area` and `merge_gap` (2 joins a brow to its eye). The cut refuses to
  write anything if it finds a different number of pieces than you named. When it does, fix the
  box (keep it off the sheet's edge lines) or the labels, never the count check.
- `faceless`: poses turned away from camera.
- `face`: where eyes, nose and mouth sit, as shares of the face width found on each pose. Tune
  these on the model sheet with "Show face guides" on. Also `blink` (the closed-eye piece) and
  `shout_mouth`.
- `expressions`: named feelings (`pose`, `eyes` as `[left, right]` or `[piece, "mirror"]`,
  `mouth`, `tilt` in degrees for sad or angry brows, `lift`).
- `visemes`: the mouth for each sound group (`rest`, `MBP`, `AI`, `E`, `O`, `U`, `FV`, `L`, `etc`,
  `open`).

Faces are found automatically as the highest large skin-coloured region of each pose. If one
lands wrong, set it by hand in `face_overrides` (`{"<pose>": {"box": [...], "beard_y": n}}`).
Episodes choose a character with `"character": "<name>"` in `episode.json`.
