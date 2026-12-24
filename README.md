# Cinematic Comic Studio V2 (first version)

## Get the installer
1. Create a GitHub repository and upload everything in this folder, including `.github`.
2. Open Actions > Build installer (it starts on upload, or press Run workflow).
3. When it is green, download the CinematicComicStudioV2_Setup artifact, unzip and run the .exe.
   The installer is unsigned, so Windows SmartScreen may warn: More info > Run anyway.

## Use
Import PDF > edit storyboard > optionally add Music (your own licensed file) > Export video.
Exporting again to the same file name reuses finished scenes. Autosave happens at export (ComicStudio folder).

AI art: run AUTOMATIC1111 Stable Diffusion WebUI with `--api` (GPU strongly advised, separate download)
and enter http://127.0.0.1:7860. Without it, the PDF's own pictures or plain backgrounds are used.

## Limits
- Motion is camera zoom only. No character animation or lip sync.
- Character consistency is only repeated descriptions plus a fixed seed; faces will vary.
- Narration uses installed Windows voices (English reliable). Kannada, Hindi, Tamil, Telugu, Malayalam narration is not supported.
- No character voices, dialogue detection, sound effects, automatic music, H.265, 4K, subtitle files or OCR.
