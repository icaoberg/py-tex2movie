#!/usr/bin/env python3
"""
tex2movie — LaTeX Beamer to Video converter with AI voice narration.

Converts a LaTeX Beamer presentation (.tex) to a video file where an
ElevenLabs AI voice reads the presenter notes for each slide.
Slides without notes are displayed silently for a configurable duration.

Notes are extracted from \\note{...} commands inside each \\begin{frame} block.
The presentation is compiled in handout mode (one PDF page per frame, no overlays).

Supported output formats (selected automatically from the output filename):
    .mp4  .m4v            H.264 + AAC  (default, widest compatibility)
    .ogv  .oggv           Theora + Vorbis  (open format)
    .avi                  H.264 + MP3  (legacy compatibility)
    .wmv                  WMV2 + WMA2  (Windows Media)

Python dependencies:
    pip install elevenlabs "moviepy<2" pdf2image pillow

Environment variables:
    ELEVENLABS_API_KEY   Your ElevenLabs API key (required).
                         Get one at https://elevenlabs.io/

System dependencies:
    LaTeX (compiles .tex → PDF):
        Ubuntu/Debian:  sudo apt-get install texlive-full
        macOS:          brew install --cask mactex
        Windows:        https://miktex.org/

    ffmpeg:
        Ubuntu/Debian:  sudo apt-get install ffmpeg libavcodec-extra
        macOS:          brew install ffmpeg
        Windows:        https://ffmpeg.org/download.html

    Poppler (converts PDF → images):
        Ubuntu/Debian:  sudo apt-get install poppler-utils
        macOS:          brew install poppler
        Windows:        https://github.com/oschwartz10612/poppler-windows

Usage:
    python tex2movie.py presentation.tex
    python tex2movie.py presentation.tex --voice EXAVITQu4vr4xnSDxMaL --silent 5
    python tex2movie.py presentation.tex --output ~/Videos/talk.mp4
"""

import sys
import os
import re
import asyncio
import tempfile
import subprocess
import shutil
import argparse
from datetime import date
from pathlib import Path

# ---------------------------------------------------------------------------
# Dependency checks with helpful error messages
# ---------------------------------------------------------------------------

def _require(package: str, import_name: str | None = None):
    name = import_name or package
    try:
        __import__(name)
    except ImportError:
        print(f"Missing package '{package}'. Install it with:\n  pip install {package}\n")
        sys.exit(1)

_require("elevenlabs", "elevenlabs")
_require("moviepy", "moviepy")
_require("pdf2image", "pdf2image")
_require("PIL", "PIL")

from elevenlabs.client import ElevenLabs  # noqa: E402
from moviepy.editor import (              # noqa: E402
    ImageClip, AudioFileClip, concatenate_videoclips
)
from pdf2image import convert_from_path # noqa: E402
from PIL import Image                   # noqa: E402

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

DEFAULT_VOICE = "nPczCjzI2devNBz1zQrb"   # ElevenLabs "Brian" voice (professional male)
ELEVENLABS_MODEL = "eleven_multilingual_v2"

_elevenlabs_client = ElevenLabs(api_key=os.environ.get("ELEVENLABS_API_KEY"))
DEFAULT_SILENCE = 3.0                  # seconds for slides without notes
VIDEO_FPS = 24
MAX_VIDEO_WIDTH = 1920
MAX_VIDEO_HEIGHT = 1080

# Map output file extension → ffmpeg codec settings
FORMAT_MAP = {
    ".mp4":  {"codec": "libx264",    "audio_codec": "aac",        "temp_suffix": ".temp.m4a"},
    ".m4v":  {"codec": "libx264",    "audio_codec": "aac",        "temp_suffix": ".temp.m4a"},
    ".ogv":  {"codec": "libtheora",  "audio_codec": "libvorbis",  "temp_suffix": ".temp.ogg"},
    ".oggv": {"codec": "libtheora",  "audio_codec": "libvorbis",  "temp_suffix": ".temp.ogg"},
    ".avi":  {"codec": "libx264",    "audio_codec": "mp3",        "temp_suffix": ".temp.mp3"},
    ".wmv":  {"codec": "wmv2",       "audio_codec": "wmav2",      "temp_suffix": ".temp.wma"},
}
VALID_EXTENSIONS = list(FORMAT_MAP.keys())

# ---------------------------------------------------------------------------
# Step 1 – Extract presenter notes from Beamer .tex source
# ---------------------------------------------------------------------------

def _extract_braced(text: str, start: int) -> tuple[str, int]:
    """
    Given *text* and the index of an opening '{', return (content, end_index)
    where content is the text inside the balanced braces and end_index is the
    position immediately after the closing '}'.
    """
    depth = 0
    result: list[str] = []
    i = start
    while i < len(text):
        ch = text[i]
        if ch == '{':
            depth += 1
            if depth > 1:
                result.append(ch)
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return ''.join(result), i + 1
            result.append(ch)
        else:
            if depth > 0:
                result.append(ch)
        i += 1
    return ''.join(result), len(text)


def _strip_latex(text: str) -> str:
    """
    Convert LaTeX source to plain prose suitable for TTS.
    Handles the most common Beamer/LaTeX constructs.
    """
    # Unescape common LaTeX special characters
    text = text.replace('\\%', '%').replace('\\&', 'and').replace('\\$', '$')
    text = text.replace('\\_', '_').replace('\\#', '#').replace('\\{', '{').replace('\\}', '}')

    # Line break / paragraph commands → space
    text = re.sub(r'\\\\(\[[^\]]*\])?', ' ', text)
    text = re.sub(r'\\newline\b', ' ', text)
    text = re.sub(r'\\par\b', ' ', text)
    text = text.replace('~', ' ')

    # Math: $...$ and $$...$$ — replace with placeholder
    text = re.sub(r'\$\$[\s\S]*?\$\$', 'equation', text)
    text = re.sub(r'\$[^$]*?\$', 'equation', text)

    # \begin{...}...\end{...} environments — keep content
    text = re.sub(r'\\begin\{[^}]*\}', '', text)
    text = re.sub(r'\\end\{[^}]*\}', '', text)

    # \textbf{}, \textit{}, \emph{}, \alert{}, \structure{} etc. — keep arg
    text = re.sub(
        r'\\(?:textbf|textit|textrm|texttt|textsf|emph|alert|structure|underline|mbox)\s*\{([^}]*)\}',
        r'\1', text
    )

    # \footnote{} — drop
    text = re.sub(r'\\footnote\s*\{[^}]*\}', '', text)

    # \url{} and \href{}{} — keep display text
    text = re.sub(r'\\href\s*\{[^}]*\}\s*\{([^}]*)\}', r'\1', text)
    text = re.sub(r'\\url\s*\{[^}]*\}', '', text)

    # \cite{} — drop
    text = re.sub(r'\\cite\s*(?:\[[^\]]*\])?\s*\{[^}]*\}', '', text)

    # \item — replace with newline
    text = re.sub(r'\\item\s*(?:\[[^\]]*\])?', '\n', text)

    # Any remaining \command[...]{...} or \command{...} — keep braced content
    text = re.sub(r'\\[a-zA-Z@]+\*?\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}', r'\1', text)

    # Any remaining \command — remove
    text = re.sub(r'\\[a-zA-Z@]+\*?\s*', '', text)

    # Collapse whitespace
    text = re.sub(r'\n{3,}', '\n\n', text)
    text = re.sub(r'[ \t]+', ' ', text)

    return text.strip()


def extract_notes_from_tex(tex_path: str) -> list[str]:
    """
    Parse a Beamer .tex file and return one presenter-note string per frame.
    Empty string is returned for frames with no \\note{} command.
    """
    with open(tex_path, encoding='utf-8', errors='replace') as f:
        content = f.read()

    # Remove line comments (% not preceded by \)
    content = re.sub(r'(?<!\\)%[^\n]*', '', content)

    notes: list[str] = []

    # Locate every \begin{frame} / \end{frame} pair
    frame_begin = re.compile(r'\\begin\s*\{frame\}')
    frame_end = re.compile(r'\\end\s*\{frame\}')

    # Pattern that matches \note with optional overlay spec and optional [] arg,
    # followed by the opening brace of the note body.
    note_start = re.compile(r'\\note\s*(?:<[^>]*>)?\s*(?:\[[^\]]*\])?\s*\{')

    pos = 0
    while pos < len(content):
        m_begin = frame_begin.search(content, pos)
        if not m_begin:
            break

        m_end = frame_end.search(content, m_begin.end())
        if not m_end:
            break

        frame_body = content[m_begin.end():m_end.start()]

        # Collect all \note{...} blocks within this frame
        frame_notes: list[str] = []
        note_pos = 0
        while True:
            nm = note_start.search(frame_body, note_pos)
            if not nm:
                break
            brace_start = nm.end() - 1          # index of the opening '{'
            note_content, after = _extract_braced(frame_body, brace_start)
            frame_notes.append(note_content)
            note_pos = after

        combined = ' '.join(frame_notes)
        notes.append(_strip_latex(combined))

        pos = m_end.end()

    return notes


# ---------------------------------------------------------------------------
# Step 2 – Compile .tex → PDF → slide images
# ---------------------------------------------------------------------------

def _find_latex() -> str:
    """Return the path to the first available LaTeX compiler."""
    for name in ("pdflatex", "lualatex", "xelatex"):
        path = shutil.which(name)
        if path:
            return path
    raise RuntimeError(
        "No LaTeX compiler found. Install TeX Live or MiKTeX:\n"
        "  Ubuntu/Debian:  sudo apt-get install texlive-full\n"
        "  macOS:          brew install --cask mactex\n"
        "  Windows:        https://miktex.org/"
    )


def _run_latex(latex: str, tex_file: Path, output_dir: str, cwd: Path) -> None:
    """Run the LaTeX compiler once, raising RuntimeError on failure."""
    result = subprocess.run(
        [latex, "-interaction=nonstopmode", f"-output-directory={output_dir}", str(tex_file)],
        capture_output=True, text=True, cwd=str(cwd),
    )
    if result.returncode != 0:
        # Show the last 3 000 chars of the log for debugging
        log = (result.stdout + result.stderr)[-3000:]
        raise RuntimeError(f"LaTeX compilation failed:\n{log}")


def compile_tex_to_images(tex_path: str, output_dir: str) -> list[str]:
    """
    Compile a Beamer .tex file to PDF (handout mode, one page per frame)
    and render each page as a PNG. Returns a sorted list of image paths.
    """
    latex = _find_latex()
    src = Path(tex_path).resolve()
    stem = src.stem

    # Write a small wrapper that activates handout mode without touching the
    # original file. Handout mode collapses overlays to one page per frame.
    wrapper_stem = f"{stem}_handout"
    wrapper_path = Path(output_dir) / f"{wrapper_stem}.tex"
    wrapper_path.write_text(
        f"\\PassOptionsToClass{{handout}}{{beamer}}\n"
        f"\\input{{{src}}}\n",
        encoding='utf-8',
    )

    print(f"  Compiling with {Path(latex).name} (handout mode) …")
    try:
        _run_latex(latex, wrapper_path, output_dir, src.parent)
        _run_latex(latex, wrapper_path, output_dir, src.parent)   # second pass for refs
    except RuntimeError as exc:
        print(f"  Warning: handout compilation failed ({exc!s:.120})")
        print("  Falling back to standard compilation …")
        # Fallback: compile the original file without handout wrapper
        _run_latex(latex, src, output_dir, src.parent)
        _run_latex(latex, src, output_dir, src.parent)
        wrapper_stem = stem

    pdf_path = Path(output_dir) / f"{wrapper_stem}.pdf"
    if not pdf_path.exists():
        pdfs = sorted(Path(output_dir).glob("*.pdf"))
        if not pdfs:
            raise RuntimeError("LaTeX did not produce a PDF file.")
        pdf_path = pdfs[0]

    print("  Converting PDF → images …")
    pages = convert_from_path(str(pdf_path), dpi=150)

    image_paths: list[str] = []
    for i, page in enumerate(pages):
        img = page.convert("RGB").resize((MAX_VIDEO_WIDTH, MAX_VIDEO_HEIGHT), Image.LANCZOS)
        img_path = os.path.join(output_dir, f"slide_{i + 1:04d}.png")
        img.save(img_path, "PNG")
        image_paths.append(img_path)

    print(f"  {len(image_paths)} slide image(s) ready.")
    return image_paths


# ---------------------------------------------------------------------------
# Step 3 – Generate TTS audio with ElevenLabs
# ---------------------------------------------------------------------------

async def _tts(text: str, path: str, voice: str) -> None:
    def _call() -> bytes:
        chunks = _elevenlabs_client.text_to_speech.convert(
            voice_id=voice,
            text=text,
            model_id=ELEVENLABS_MODEL,
        )
        return b"".join(chunks)

    audio = await asyncio.to_thread(_call)
    with open(path, "wb") as f:
        f.write(audio)


def _audio_duration(path: str) -> float:
    clip = AudioFileClip(path)
    dur = clip.duration
    clip.close()
    return dur


async def generate_audio_files(
    notes: list[str],
    audio_dir: str,
    voice: str,
) -> list[tuple[str | None, float]]:
    """
    For each note, generate an MP3 file and return (path, duration).
    Slides without notes get (None, None) — duration filled in later.
    """
    results: list[tuple[str | None, float]] = []
    for i, note in enumerate(notes):
        if note:
            path = os.path.join(audio_dir, f"audio_{i + 1:04d}.mp3")
            print(f"  Slide {i + 1}: generating narration ({len(note)} chars) …")
            await _tts(note, path, voice)
            duration = _audio_duration(path)
            results.append((path, duration))
        else:
            results.append((None, None))   # duration filled in later
    return results


# ---------------------------------------------------------------------------
# Step 4 – Assemble the video with moviepy
# ---------------------------------------------------------------------------

def assemble_video(
    image_paths: list[str],
    audio_info: list[tuple[str | None, float | None]],
    silence: float,
    output_path: str,
    author: str = "",
    group: str = "",
    center: str = "",
    copyright: str = "",
    codec: str = "libx264",
    audio_codec: str = "aac",
    temp_suffix: str = ".temp.m4a",
) -> None:
    """Combine slide images with their audio tracks into a single video."""
    if len(image_paths) != len(audio_info):
        raise ValueError(
            f"Slide count mismatch: {len(image_paths)} images vs "
            f"{len(audio_info)} audio entries."
        )

    clips = []
    for i, (img_path, (audio_path, duration)) in enumerate(
        zip(image_paths, audio_info)
    ):
        actual_duration = duration if duration is not None else silence
        print(
            f"  Slide {i + 1}: {actual_duration:.1f}s "
            f"({'narrated' if audio_path else 'silent'})"
        )
        clip = ImageClip(img_path, duration=actual_duration)
        if audio_path:
            clip = clip.set_audio(AudioFileClip(audio_path))
        clips.append(clip)

    print("  Concatenating clips …")
    final = concatenate_videoclips(clips, method="compose")

    print(f"  Writing {output_path} …")
    ffmpeg_params = []
    if author:
        ffmpeg_params += ["-metadata", f"artist={author}", "-metadata", f"author={author}"]
    if group:
        ffmpeg_params += ["-metadata", f"album_artist={group}", "-metadata", f"publisher={group}"]
    if center:
        ffmpeg_params += ["-metadata", f"organization={center}"]
    if copyright:
        ffmpeg_params += ["-metadata", f"copyright={copyright}"]
    ffmpeg_params += ["-metadata", f"date={date.today().isoformat()}"]
    final.write_videofile(
        output_path,
        fps=VIDEO_FPS,
        codec=codec,
        audio_codec=audio_codec,
        temp_audiofile=str(Path(output_path).with_suffix(temp_suffix)),
        remove_temp=True,
        verbose=False,
        logger=None,
        ffmpeg_params=ffmpeg_params if ffmpeg_params else None,
    )
    final.close()
    for clip in clips:
        clip.close()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Convert a LaTeX Beamer presentation to a video with AI voice narration.\n"
            "An ElevenLabs AI voice reads the \\note{} content for each slide.\n"
            "Slides without notes are shown silently for a configurable duration.\n"
            "\n"
            "Requires ELEVENLABS_API_KEY environment variable. Get a key at https://elevenlabs.io/"
        ),
        epilog=(
            "examples:\n"
            "  %(prog)s talk.tex\n"
            "  %(prog)s talk.tex --output ~/Videos/talk.mp4\n"
            "  %(prog)s talk.tex --output talk.wmv\n"
            "  %(prog)s talk.tex --voice EXAVITQu4vr4xnSDxMaL --silent 5\n"
            "  %(prog)s talk.tex --author 'Jane Smith' --group 'Research Lab'\n"
            "\n"
            "supported output formats:\n"
            "  .mp4 / .m4v   H.264 + AAC      (default, widest compatibility)\n"
            "  .ogv / .oggv  Theora + Vorbis  (open format)\n"
            "  .avi          H.264 + MP3      (legacy compatibility)\n"
            "  .wmv          WMV2 + WMA2      (Windows Media)\n"
            "\n"
            "browse available voices at: https://elevenlabs.io/voice-library"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("tex_file", help="Path to the input Beamer .tex file.")
    parser.add_argument(
        "--voice",
        default=DEFAULT_VOICE,
        metavar="VOICE_ID",
        help=(
            "ElevenLabs voice ID (default: %(default)s — 'Brian'). "
            "Browse voices at https://elevenlabs.io/voice-library and copy the voice ID."
        ),
    )
    parser.add_argument(
        "--silent",
        type=float,
        default=DEFAULT_SILENCE,
        metavar="SECONDS",
        help="Duration in seconds to show slides that have no notes (default: %(default)s).",
    )
    parser.add_argument(
        "--output",
        default=None,
        metavar="PATH",
        help=(
            "Output video path. The format is determined by the file extension "
            f"({', '.join(VALID_EXTENSIONS)}). "
            "Defaults to the input filename with a .mp4 extension."
        ),
    )
    parser.add_argument(
        "--author",
        default="Ivan Cao-Berg",
        metavar="NAME",
        help="Author name to embed in the video metadata (default: %(default)s).",
    )
    parser.add_argument(
        "--group",
        default="Biomedical Applications Group",
        metavar="NAME",
        help="Group name to embed in the video metadata (default: %(default)s).",
    )
    parser.add_argument(
        "--center",
        default="Pittsburgh Supercomputing Center",
        metavar="NAME",
        help="Center name to embed in the video metadata (default: %(default)s).",
    )
    parser.add_argument(
        "--copyright",
        default=f"{date.today().year} Ivan Cao-Berg at the Pittsburgh Computing Center in Carnegie Mellon University",
        metavar="TEXT",
        help="Copyright string to embed in the video metadata (default: %(default)s).",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    tex_path = Path(args.tex_file).resolve()
    if not tex_path.exists():
        print(f"Error: file not found: {tex_path}")
        sys.exit(1)
    if tex_path.suffix.lower() != ".tex":
        print(f"Error: expected a .tex file, got: {tex_path.suffix}")
        sys.exit(1)

    output_path = Path(args.output).resolve() if args.output else tex_path.with_suffix(".mp4")
    ext = output_path.suffix.lower()
    if ext not in FORMAT_MAP:
        print(f"Error: unsupported output format '{ext}'. Valid extensions: {', '.join(VALID_EXTENSIONS)}")
        sys.exit(1)
    fmt = FORMAT_MAP[ext]

    print("=" * 60)
    print("tex2movie — Beamer → Video converter")
    print("=" * 60)
    print(f"  Input  : {tex_path}")
    print(f"  Output : {output_path}")
    print(f"  Voice  : {args.voice}")
    print(f"  Silence: {args.silent}s per slide without notes")
    print(f"  Author : {args.author}")
    print(f"  Group  : {args.group}")
    print(f"  Center : {args.center}")
    print(f"  Copyright: {args.copyright}")
    print()

    with tempfile.TemporaryDirectory(prefix="tex2movie_") as tmpdir:

        # 1. Extract notes
        print("Step 1 – Extracting presenter notes from .tex source …")
        notes = extract_notes_from_tex(str(tex_path))
        n_with = sum(1 for n in notes if n)
        print(f"  {len(notes)} frame(s) found, {n_with} with presenter notes.\n")

        # 2. Compile .tex → PDF → slide images
        print("Step 2 – Compiling and rendering slides …")
        image_paths = compile_tex_to_images(str(tex_path), tmpdir)
        print()

        # Reconcile slide counts (overlays or hidden frames may cause a mismatch)
        if len(image_paths) != len(notes):
            print(
                f"  Warning: .tex has {len(notes)} frame(s) but PDF has "
                f"{len(image_paths)} page(s). Truncating to the shorter list."
            )
            count = min(len(image_paths), len(notes))
            image_paths = image_paths[:count]
            notes = notes[:count]

        # 3. TTS audio
        print("Step 3 – Generating AI narration …")
        audio_info = asyncio.run(
            generate_audio_files(notes, tmpdir, args.voice)
        )
        print()

        # 4. Assemble video
        print("Step 4 – Assembling video …")
        assemble_video(
            image_paths, audio_info, args.silent, str(output_path),
            args.author, args.group, args.center, args.copyright,
            **fmt,
        )

    print()
    print("Done!")
    print(f"  Video saved to: {output_path}")


if __name__ == "__main__":
    main()
