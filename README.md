# Bestfoot

Looks through your photo folders, finds the photos you are in, picks a varied set of the best ones,
rates it, and helps you write a Tinder bio. Runs on your computer only. Photos are read, never changed or uploaded.

## What you need

- Linux and [uv](https://docs.astral.sh/uv/). Built and used on Fedora with KDE; other systems are untested.
- An NVIDIA card makes the scan much faster. Without one it falls back to the processor.
- About 860 MB for the models, downloaded and checked on the first run. After that it works offline.
- Optional: [Ollama](https://ollama.com) with a model that can see pictures, for the second look, the rating and bio
  drafts. A 4B model is enough.

## Start

    git clone https://github.com/Armucha/bestfoot
    cd bestfoot
    uv run bestfoot

The page opens at http://127.0.0.1:7788. Work through the steps and press **Save profile**.
You get `~/Pictures/Tinder profile <date>/` with numbered JPEGs (4:5, no location or camera data) and `bio.txt`.
A set can hold 6 photos, Tinder's limit (`MAX_PHOTOS` in `config.py`).
The Files step lists where those copies and the originals are; click a path to open its folder, or copy it.

`uv run bestfoot scan` does the gallery step in the terminal. A stopped scan continues where it left off.

## How it decides

1. **Scan** (`imaging.py`, `scan.py`): skips identical copies, finds faces (YuNet), turns them into numbers for
   matching (SFace), measures sharpness, light, smile, eyes and head turn (MediaPipe), and stores a CLIP
   description and an aesthetic score.
2. **You** (`people.py`): faces are grouped into people and you point at yourself.
3. **Score** (`score.py`): technical quality, expression, composition and how recent the photo is. Screenshots,
   documents and nudity are dropped. Sunglasses, mirrors, children and big groups count against a photo.
   There is no attractiveness score. The weights are at the top of the file and in `build`.
4. **Second look** (`llm.py`): a vision model in Ollama checks the top photos. Cloud models are ignored. The report on
   the Photos step compares the scores with and without it (`score.second_look`). A set you arranged is never replaced.
5. **Set** (`score.choose`): opens with a clear face, then rewards variety: full length, doing something, out somewhere.

## Photos you never want to see

On the Photos step press **Hide photos**, cross out as many as you like, and confirm. Near-identical shots of the same
moment go with them. Details also has "Never show this photo again" for a single shot. Hidden photos stay hidden after a
new scan; "See hidden photos" at the bottom of the page brings them back. Photos that look empty (a box or a car mistaken
for a face) are left out automatically and listed in the same place.

## Rating

The Rating step scores your set from 1 to 10 and shows which of your own photos would raise it. The model only scores
concrete things about one photo at a time (`llm.rate`): face, light, focus, background, expression and what it shows of
your life. It is asked three times and the middle score counts. Everything about the set as a whole is counted in
`rating.py`, so every suggestion is tested by scoring the set with that change before it is shown. Scores are kept per
photo and framing, so a second rating only looks at what is new. Photographs are scored, never looks.

## Favourites

The star on a photo puts it in the Favourites row at the top. Stars survive new scans. They are bookmarks: they do not
change the ranking or what "Choose again for me" picks, and a starred photo is never hidden along with a similar shot.

## Data

Everything learned is in `~/.local/share/bestfoot`, including face data for other people in your photos.
"Delete everything Bestfoot has learned" on the Gallery step removes it. Models stay in `models/`.

Environment variables: `BESTFOOT_DATA`, `BESTFOOT_MODELS`, `BESTFOOT_EXPORT`, `BESTFOOT_PORT`.

## Tests

    uv run pytest

## Credits

Bundled here:

- `bestfoot/aesthetic_head.npz` is the `sac+logos+ava1-l14-linearMSE` head from
  [improved-aesthetic-predictor](https://github.com/christophschuhmann/improved-aesthetic-predictor) (Apache 2.0, see
  `bestfoot/aesthetic_head-LICENSE.txt`). Changed: its linear layers are multiplied into one by
  `scripts/extract_aesthetic_head.py`.
- [Schibsted Grotesk](https://github.com/schibsted/schibsted-grotesk) (SIL Open Font License, see
  `bestfoot/static/SchibstedGrotesk-OFL.txt`).

Downloaded on the first run, each under its own licence: YuNet and SFace from OpenCV, MediaPipe Face Landmarker from
Google, and CLIP ViT-L/14 from OpenAI as converted by Xenova.

Not connected to or endorsed by Tinder.
