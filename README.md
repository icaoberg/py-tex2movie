# tex2movie — LaTeX Beamer to Video Converter

**Version 0.4**

Converts a LaTeX Beamer presentation (`.tex`) to an MP4 video. An AI voice reads
the presenter notes (`\note{...}`) for each slide. Slides without notes are
displayed silently for a configurable duration.

## How It Works

1. **Extract notes** — parses `\note{...}` commands from each `\begin{frame}` block in the `.tex` source
2. **Compile slides** — compiles the Beamer file in handout mode (`pdflatex`/`lualatex`/`xelatex`) to produce one PDF page per frame, then renders pages to PNG with pdf2image
3. **Generate narration** — creates MP3 audio for each slide's notes using ElevenLabs AI voices (requires `ELEVENLABS_API_KEY`)
4. **Assemble video** — combines slide images and audio into a single MP4 using `moviepy`

## Requirements

### Python packages

```bash
pip install elevenlabs "moviepy<2" pdf2image pillow
```

### Environment variables

```bash
export ELEVENLABS_API_KEY=your_key_here   # required — get one at https://elevenlabs.io/
```

### System packages

**LaTeX** (compiles `.tex` → PDF):

| OS | Command |
|----|---------|
| Ubuntu / Debian / WSL | `sudo apt-get install texlive-full` |
| macOS | `brew install --cask mactex` |
| Windows | [miktex.org](https://miktex.org/) |

**Poppler** (converts PDF pages to images):

| OS | Command |
|----|---------|
| Ubuntu / Debian / WSL | `sudo apt-get install poppler-utils` |
| macOS | `brew install poppler` |
| Windows | [github.com/oschwartz10612/poppler-windows](https://github.com/oschwartz10612/poppler-windows) |

**Extra ffmpeg codecs** (required for `.avi` and `.wmv` output on Ubuntu/Debian):

```bash
sudo apt install ffmpeg libavcodec-extra
```

## Usage

```bash
python tex2movie.py <presentation.tex> [options]
```

The output MP4 is saved in the same directory as the input file, using the same
base filename (e.g. `presentation.tex` → `presentation.mp4`).

### Options

| Option | Default | Description |
|--------|---------|-------------|
| `--voice VOICE_ID` | `nPczCjzI2devNBz1zQrb` (Brian) | ElevenLabs voice ID — browse at https://elevenlabs.io/voice-library |
| `--silent SECONDS` | `3.0` | Duration to show slides that have no presenter notes |
| `--output PATH` | same name as input | Override the output video path |
| `--author NAME` | `Ivan Cao-Berg` | Author name embedded in video metadata |
| `--group NAME` | `Biomedical Applications Group` | Group name embedded in video metadata |
| `--center NAME` | `Pittsburgh Supercomputing Center` | Center name embedded in video metadata |
| `--copyright TEXT` | current year + author/institution | Copyright string embedded in video metadata |

### Examples

```bash
# Basic usage
python tex2movie.py talk.tex

# Use a different ElevenLabs voice (paste the voice ID from the Voice Library)
python tex2movie.py talk.tex --voice TX3LPaxmHKxFdv7VOQHJ

# Show silent slides for 5 seconds
python tex2movie.py talk.tex --silent 5

# Specify a custom output path
python tex2movie.py talk.tex --output ~/Videos/output.mp4

# Override metadata
python tex2movie.py talk.tex --author "Jane Smith" --group "Research Lab"
```

### Browsing available voices

Visit the [ElevenLabs Voice Library](https://elevenlabs.io/voice-library), pick a voice,
and copy its **Voice ID** to use with `--voice`.

Some premade voices:

| Voice ID | Name | Style |
|----------|------|-------|
| `nPczCjzI2devNBz1zQrb` | Brian | English (US), male, professional |
| `21m00Tcm4TlvDq8ikWAM` | Rachel | English (US), female, calm |
| `JBFqnCBsd6RMkjVDRZzb` | George | English (UK), male, warm |
| `XB0fDUnXU5powFXDhCwa` | Charlotte | English (UK), female, clear |

## Adding Presenter Notes in Beamer

Place `\note{...}` inside each `\begin{frame}...\end{frame}` block:

```latex
\begin{frame}{Introduction}
  \begin{itemize}
    \item First point
    \item Second point
  \end{itemize}
  \note{Welcome to this presentation. Today I will cover two main points.}
\end{frame}

\begin{frame}{Results}
  % slide content
  \note{Here we see the key results of our study.
        Notice the significant improvement in performance.}
\end{frame}
```

Frames with no `\note{}` command are shown silently for the duration set by `--silent`.

Multiple `\note{}` commands in a single frame are concatenated.

## Troubleshooting

**`No LaTeX compiler found`**
Install TeX Live (`texlive-full`) and make sure `pdflatex` is on your `PATH`.

**`poppler` / `pdfinfo` not found**
Install Poppler utilities (see Requirements above).

**Slide and note counts do not match**
This can happen if overlays are not fully collapsed. The script compiles in
handout mode automatically. If the mismatch persists, it truncates to the
shorter of the two lists and prints a warning.

**Poor slide rendering quality**
Increase the DPI by editing `dpi=150` in `compile_tex_to_images()` inside
`tex2movie.py`. Higher DPI produces sharper images but takes longer.

---

Copyright (C) 2026 icaoberg, Carnegie Mellon University

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later version.

This program is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See the [GNU General Public License](LICENSE) for more details.
