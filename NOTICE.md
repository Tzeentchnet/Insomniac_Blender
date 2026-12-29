# Notices and research attribution

Insomniac Asset IO is licensed under GPL-3.0-or-later.

The Resistance: Fall of Man, Tools of Destruction, Resistance 2, and
Resistance 3 implementations were independently written in Python from
publicly documented structures, observed behavior, and bounded analysis of
legally obtained game data. They incorporate format knowledge published by
GPL-licensed projects, primarily:

- **InsomniaToolset**, PredatorCZ and contributors  
  <https://github.com/PredatorCZ/InsomniaToolset>
- **ReChimera**, ReChimera contributors  
  <https://github.com/Mrroboto9819/ReChimera>
- **ReLunacy**, VELD-Dev, NefariousTechSupport, and ReLunacy contributors
  <https://github.com/VELD-Dev/ReLunacy>

The Tools of Destruction `DEBUG.DAT` and Resistance: Fall of Man
`ps3debug.dat` name-table section IDs and record layouts, and the old-engine
shader rendering-mode names, follow research published by ReLunacy
(@VELD-Dev, @NefariousTechSupport, and @Neigy / Fianshoo). Counts, index
pairing, GUID encoding, and the RFoM kind-to-family mapping were re-verified
against our own disc builds before adoption.

The location of the gameplay class number (the `0x25200` payload of a
record's embedded IGHW block) and the TOD `kVTGenEnums` class-name table
also follow ReLunacy's research. The RFoM table location and the row layout
were established and checked on our discs. The Tools of Destruction
collision face-word layout was first decoded by @sowelilili
(ReLunacy-ToD-tools); ReLunacy traced its flag bit 0 to the game's
wall-jump check. ReLunacy also documented the per-face material-byte offset
and the interleaved vertex slot order of TOD collision. Naming those
material bytes from the `kMaterialID` enum table was established and
checked on our disc.

The Tools of Destruction gameplay context section IDs and record layouts
(volumes, paths, Clues, controllers, pods, areas, and scents) follow
ReLunacy's research. The Clue and area record layouts, the volume shape
byte, and the volume half-extent were corrected or established on our disc.

The old-engine fog, bloom, and lighting-root offsets (TOD `0x7100` and
`0x8B00`, RFoM `0x8A00`) follow ReLunacy's research and were checked on our
discs. The TOD baked-lightmap pools (`0x5400`/`0x5410`), the Tie and UFrag
lightmap indices, and the Tie lightmap-UV stream also follow ReLunacy; the
stream's start offset was corrected on our disc. The old-engine cubemap
layout (`0x5920` with `0x9650`/`0x9950` payloads) and its HDR alpha encoding
also follow ReLunacy, as do the TOD animated-UV (`0x5C00`) and sky
(`0x8150`-`0x8170`) layouts, the meaning of the TOD Tie shader use bits and
constant vectors, and the TOD and RFoM vertex light and coverage. The
description of R3's vertex light scale, lightmap brightness scale, and second
terrain layer is based on its research on later games and was checked on our
disc. The RFoM baked light (the `0x5500` lightmaps and the light colors, streams,
and scales of terrain and Ties) follows ReLunacy too. The lightmap channel order,
the direction signs, and the scales were checked on our disc.

Tools of Destruction animation behavior was additionally checked through
bounded static control-flow analysis using the MIT-licensed **Qwark's
Awakening** recompilation framework:

- **Qwark's Awakening**, undecuple and contributors
  <https://github.com/undecuple/qwarks-awakening>

Additional architectural and community references:

- Resistance: Fall of Man Recomp, miroslavdanutalexandru-alt and contributors
  <https://github.com/miroslavdanutalexandru-alt/Resistance-Fall-of-Man-Recomp>
- resistance-fall-of-man-pc-recomp, Simon3Sarkis
  <https://github.com/Simon3Sarkis/resistance-fall-of-man-pc-recomp>
- resistance-recomp, erikomis and contributors
  <https://github.com/erikomis/resistance-recomp>
- Resistance3Port, miroslavdanutalexandru-alt and contributors
- Insomniac Engine AllExtractor, Lukas Cone
- WebWorksTools, okangel12345 and contributors
- Luna Engine IO Tools, Pcniado and contributors

The Burning Skies PVRTC-II 4bpp decoder is derived from the PowerVR SDK
texture decompression reference and its Vita3K PVRTC-II implementation:

- **PowerVR Native SDK**, Imagination Technologies Ltd.
  <https://github.com/powervr-graphics/Native_SDK>
- **Vita3K**, Vita3K contributors
  <https://github.com/Vita3K/Vita3K>

The applicable PowerVR SDK code is provided under the MIT License:

Copyright (c) Imagination Technologies Ltd.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

No game data, keys, decrypted executables, or proprietary assets are included.
Insomniac Games and Sony Interactive Entertainment are not affiliated with
this project.
