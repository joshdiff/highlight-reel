# highlight-reel

Sports highlight reels for videographers, built by [Claude Code](https://claude.com/claude-code).

Film a day of games for any number of teams. In one sitting, highlight-reel then:
- finds each player (or each team's best moments) in the full-game footage;
- picks and orders the plays;
- directs a virtual camera that follows the player, switches to the ball on shots and passes, and pans back for the celebration;
- grades, brands and exports a reel for every client, in every aspect ratio they need.

Player profiles get smarter with every game: reference photos, which identifying cues proved reliable, how they play, and what the client asked to keep or drop.

- **Sports:** soccer, basketball, volleyball (sport packs in `sports/`; add more the same way)
- **Footage:** short clips, long continuous recordings, AI-camera full matches; any camera mix in one game (Canon/Sony/Panasonic Log, iPhone HDR/Apple Log, GoPro, DJI, Veo/Trace/Pixellot)
- **Finishing:** ffmpeg (no editing app needed), DaVinci Resolve (via its MCP server), or an FCPXML handoff to Final Cut / Premiere
- **Deliverables:** social reel, recruiting tape, scoring reel, season reel. Any of 9:16, 1:1, 4:5, 16:9.

## Two ways to use it

- **`/hr-game`: you stay in charge.** A model finds the plays, you confirm them, and the video is laid out in your Resolve project. You grade and export. Described under [Live clip review](#live-clip-review-experimental) and [Moments and packages](#moments-and-packages-experimental).
- **`/hr-session`, then `/highlight-reel`: automatic.** Claude answers everything after the first questions, up to the finished files.

| `/hr-game` step | Who |
|---|---|
| Copy the clips into a folder named `YYYY-MM-DD vs Opponent` | you |
| Open the review page (`review.py`) | Claude |
| Say who plays, in which colors, which plays; press Start | you |
| Scan every clip (`tag.py`), then a second look (`closer.py`) | automatic, Gemini |
| Approve or deny the plays, fix the numbers | you |
| Save to the library (`moments.py add`) | Claude |
| Say which video: postgame, weekend, season, recruiting | you |
| Pick the plays (`moments.py package`), frame the vertical one (`follow.py`) | Claude, Gemini |
| Open the season project in Resolve | you |
| Fill it (`resolve_put.py`) | Claude |
| Grade the game once in its color group, finish the edit | you |
| Fixes for single clips under your grade, stills, covers, softer screams for the video you're about to export | Claude, only if you ask |
| Export | you |

## The automatic route

```
/hr-session  — plan the day: game folders → cameras → teams → orders (the only step that asks questions)
/highlight-reel run — processes the queue on its own, resumable:

  per game        ingest (cameras, long-file segmentation) → survey (frames, shirt colours, detection)   — once
  per target      find (a player or team; scores every play; teaches the player profile)                — once
  per deliverable select → direct (virtual camera) → finish (ffmpeg) or Resolve → export (named per client)
```

| Command | What |
|---|---|
| `/hr-config` | One-time machine setup and dependency check |
| `/hr-library` | Clients, brands, players, teams, cameras (`/hr-profile` is an alias) |
| `/hr-game` | One game with your review, your grade and your export; run it again to go on where you left off |
| `/hr-session` | Plan a day: several games, teams, players, clients |
| `/hr-setup` | Quick path: one game, one reel |
| `/highlight-reel` | Run / resume the queue; `status`; `from <stage>` |
| `/hr-ingest`, `/hr-survey` | Game stages |
| `/hr-find` | Target stage |
| `/hr-select`, `/hr-direct`, `/hr-finish`, `/hr-export` | Deliverable stages (ffmpeg path) |
| `/hr-project`, `/hr-assemble`, `/hr-grade`, `/hr-title` | Deliverable stages (Resolve path). After your own grade, `/hr-grade` instead lists the clips that are off and fixes the ones you pick |

## Live clip review (experimental)
A page that opens in your browser, asks what to look for, and then shows only the plays a model found, for you to approve or deny while the rest are still processing. The reel builds up along the bottom.
```
cd skills/highlight-reel/scripts
GEMINI_API_KEY=… python3 review.py CLIPS_DIR            # asks: one player or the team, uniform, which plays
python3 review.py CLIPS_DIR --tagger none               # only prepare the small copies; nothing can be judged yet
```
- The first screen uses your saved players and teams (`~/.hr_work/library/`) and saves changes there. Uniform colours are asked per game. The model gets the number, uniform and look, not the name.
- The same pass can tag every good play in the game, by both teams, with play type and shirt number ("Whole game" tab, and `plays.csv` when you finish). Numbers the model can't read stay empty for you to fill in, and "possibly" your player is kept apart from a sure match.
- Each reel (a player, the team, only goals…) keeps its own choices, so one game can feed several.
- The page is served from your computer only and plays small copies kept in `~/.hr_work/review/`, so it works with the footage drive unplugged once they are made (`--no-tag` reopens a review). Delete a folder there when you're done with it.
- Goals come first, then your keeper's saves. A goal the model gives to the opponent right by your own shot is shown too, marked "Check the team". Everything else is saved but doesn't need review.
- Every goal runs from the assist to about 2 seconds of celebration. If the camera stopped in between, the clip recorded just before or after is joined. A goal with no assist or celebration in view says so, so you can check it.
- `python3 goals_timeline.py ~/.hr_work/review/<game>/reels/<reel> --name "…"` turns the approved goals into a wide and a vertical draft timeline (FCPXML) that use the original files. The vertical one starts as a centred crop.
- `python3 closer.py ~/.hr_work/review/<game>/reels/<reel>` takes a second, closer look at every goal, at our shots without a goal beside them, and at plays that are only "possibly" your player. It asks where the ball ended up, who shot and who passed, then reads shirt numbers from full-size cut-outs of the original file. It isn't told the first answer. The review page shows it as "Second look"; plays you already judged keep your answer. `--score` compares both passes with your answers.
- `python3 soften.py CLIP... --out DIR` writes a copy of each clip's sound with loud screams near the camera lowered. The crowd, whistles and kicks stay, and the originals are not changed.
- Choices are saved on every click and survive tagging again.
- "Finish review" writes `picks.json`: the full original clips with suggested trims, in order, plus all approved goals. Only the goals go to Resolve so far.
- With Gemini, the small copies are sent to Google with their sound. `tag.py` is the tagging step on its own; another model is one more function in its `TAGGERS`. It has only been tested against a stand-in server.

## Moments and packages (experimental)
Every reviewed game can go into one library of moments: who, what, result, key instant, a 1 to 5 rating, and whether you confirmed it. Videos are then picked from it. It stays in `~/.hr_work/library/moments/`.
```
python3 moments.py add ~/.hr_work/review/<game>/reels/<reel>
python3 moments.py package postgame --game "2026-12-13"
python3 moments.py package weekend --from 2026-12-12 --to 2026-12-13
python3 moments.py package season --from 2026-08-01
python3 moments.py package recruiting --player 22        # one player, strongest first, wide only
python3 resolve_put.py ~/.hr_work/packages/<name>.json --project "<the open Resolve project>"
```
- `resolve_put.py` builds the package's timelines and gives every moment its own subclip, with keywords such as `Goal`, `#22` and `5 stars` and a colour for the kind of play. The source clips get a marker over each moment and a red one on the key instant (for speed ramps and stills). Repeating it updates only what it made.
- Each game gets its own bin in `01 GAMES` (`FOOTAGE`, `MOMENTS`, `_SEQUENCES`), and packages over several games go in `02 PACKAGES`, so one project can hold a team's season. Smart Bins only search the open project. Every new timeline puts its clips in their game's color group, so you grade a game once (Color page, Group Pre-Clip) and all its sequences follow. Start with an empty project: its frame rate is set to 29.97 with the first timeline and can't be changed after.
- A goal goes into a package only after you confirmed it on the review page. A play you denied for one reel can still be used in another video and carries the keyword `Denied before`; add `--no-denied` to leave those out. "Assist by" there says who made the last pass.
- `python3 follow.py <package>.json`, run before `resolve_put.py`, makes the vertical timeline follow the player and the ball. Gemini points at both in still pictures, and the movement becomes a few Inspector keyframes you can edit. Look at the pictures it writes before you trust it. If it followed the wrong player, run it again with `--who 0123="number 8, blue headband, not number 6"`; if the frame leaves the player at the wrong time, give the strike with `--strike 0123=5.7`.
- For a video you're about to export, once its game is graded, `python3 stills.py <package>.json --out DIR --project "<project>" --sequence "<timeline>"` saves photos of the plays in that timeline as it is cut now, in your grade and at the size of the original (`--dry` only lists them; `--clip 0123,0145` names clips instead): five sharp frames around the key instant, numbered, with one sheet to pick from. Then `python3 stills.py crop DIR 01=4 03=2` crops the ones you picked to 16:9, 4:5 and 9:16, around the player that `follow.py` found or where you say with `--at 01=0.62,0.55`. The project must be open in Resolve and have a graded color group for the game; the pictures come from a temporary timeline that is taken out again, and no grade is changed. `--as-shot` instead of `--project` works without Resolve and leaves the colors of the file.
- Once you graded a game, `python3 fix.py check --project "<project>" --timeline "<timeline>" --out DIR` lists the clips that are darker or more burnt out than the game's others. `preview` saves pictures of before and after, `apply` puts one node called FIX on the clips you name, `remove` takes it out. The fix comes after your grade in Group Pre-Clip; a game graded in Group Post-Clip works too. Your group grade is never touched, and a clip with nodes of its own is left alone.
- For a Smart Bin per player, play type and rating, turn on Resolve's automatic Smart Bins for Keywords once (Preferences > User > Editing). They can't be made by script.
- On two real games the second look found all ten known goals and cut false ones from seven to two. Shots that go just wide still fool it, which is why goals need your yes. The strike marker was within about 0.2 s on seven of the ten goals.
- The scan's questions changed, so pressing Start again on a game scanned earlier sends its clips again. `--no-tag` reopens it without sending anything.

## Player profiles that learn
Each processed game adds to a player's profile:
- **Reference photos:** confirmed sightings, per kit. The next game's identification compares against them.
- **Cue reliability:** e.g. "boots identified her in 86% of sightings, the number in 43%". Identification checks the strongest cue first.
- **Dated look observations:** a haircut or a new number gets flagged instead of silently trusted.
- **Play style:** event tallies, strong foot, positions. Recruiting tapes lean on strengths.
- **Game history:** best clips and delivered files. This is the source of season reels.
- **Client feedback:** "no defensive clips", "always include assists". Every later selection obeys it.

When you plan a new game, existing players are offered most recent first, or you add a new one.

## Your data stays local
| Layer | Where | Holds |
|---|---|---|
| Machine | `~/.hr_work/config.json` | output folder, media root, default grade, ffmpeg |
| Library | `~/.hr_work/library/` | clients, brands (+ logo, fonts, music, bumpers), players (+ reference photos), teams, cameras |
| Work | `<output>/_hr/` | scratch for the current session: survey frames, shot lists, checks — deleted when the session ends |

Your footage is never copied. The Resolve path puts the original files in the timeline, trims them there and frames each play with Inspector Position/Zoom keyframes, the way you would by hand. The ffmpeg path renders its intermediates into the work area and deletes them with it. After a session, all that remains is the delivered reels, the Resolve project (pointing at your originals) and the library.

Nothing personal is in this repo. `examples/` has fictional samples of each profile type. Set `HR_HOME` to keep the library elsewhere.

## Requirements
- Claude Code
- `ffmpeg`/`ffprobe` with `lut3d`, `loudnorm`, `sidechaincompress` (Homebrew's build has them)
- Python 3 with `opencv-python numpy scipy pillow`
- Optional: DaVinci Resolve (Studio for external scripting) + a DaVinci Resolve MCP server, for the Resolve path

Colour: Log and HDR footage is converted with built-in transforms generated from the manufacturers' published curves and gamuts (`skills/highlight-reel/scripts/luts.py`). If you set an official manufacturer LUT on a camera profile, it takes priority. Add a creative LUT per brand for a house look.

## Install

**As skills (short command names, edits are live):**
```
git clone https://github.com/joshdiff/highlight-reel ~/Projects/highlight-reel
~/Projects/highlight-reel/install.sh      # checks deps, migrates old data, asks for your folders, links the skills
```
**As a plugin:**
```
/plugin marketplace add joshdiff/highlight-reel
/plugin install highlight-reel@joshdiff
```
Then run `/hr-config`. Plugin commands may appear namespaced (e.g. `/highlight-reel:hr-session`). Use one install method, not both.

Then: `/hr-library` (add a client, brand, team, players, cameras) → `/hr-game` or `/hr-session`.

## Status
1.0. Each stage's `SKILL.md` ends with **Known gaps** (the roadmap).

What's been tested:
- **Real soccer footage** (Canon Log 3 clips mixed with previously exported reels): camera detection, survey, player learning, the virtual camera in all four aspects, and branded ffmpeg finishing.
- **Long-recording segmentation, on a synthetic stand-in only:** a real game's clips joined in shooting order, with the real gaps filled by a held frame and quiet noise. It covered all four of the game's best plays, but only by selecting about half the file. Only 78% of the selected time was real play, against 72% for random picks, so ranking quality is **not** established. A real continuous recording is needed to evaluate it; the best test is a camera left rolling for a half while short clips of the same game are shot for comparison.

**Not yet tested on** real basketball/volleyball footage, phone HDR clips, or AI-camera exports: those packs and presets are written from each sport's and vendor's conventions and will be tuned on first use. The FCPXML handoff is well-formed but hasn't been test-imported into Final Cut or Premiere.

## License
MIT
