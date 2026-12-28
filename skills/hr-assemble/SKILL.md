---
name: hr-assemble
description: Highlight reel deliverable stage (Resolve path) — build this deliverable's timeline(s) in the game's Resolve project, one per aspect (teaser → sequences → finale), from the ORIGINAL clips trimmed in the timeline and framed with Inspector Pan/Tilt/Zoom keyframes (no rendered copies), at the right resolution and 29.97, with dissolves, and verify there are no gaps.
---

# hr-assemble — timelines from the originals

$ARGUMENTS

`S=$(dirname "$(find -L ~/.claude/skills ~/.claude/plugins -name hrstate.py -path '*highlight-reel/scripts/*' 2>/dev/null | head -1)")`. Shared rules: `$S/../reference/quality-bar.md`. Uses the davinci-resolve MCP.

**Scope: deliverable.** Requires `project` done; open the project in `hrstate.py get resolve.project`.

## How it works
Resolve's scripting API cannot write transform keyframes (`add_keyframe` → "'NoneType' object is not callable" on 21.1), but a timeline IMPORT can carry them. `timeline_export.py` writes one FCPXML per aspect that:
- places each play's ORIGINAL file trimmed to its `select` window (source in/out in the timeline — no copy, no render), using the file's own start timecode so Resolve links it;
- frames it with **Inspector keyframes** — Position X/Y (Pan/Tilt) and Zoom — from vcam's operator path (dead zone, eased follow, whips), reduced to the fewest keys within 3 px of the path. They land on the clip exactly like hand-set keyframes and can be edited in the Inspector;
- holds the teaser's cliffhanger as a **freeze-frame retime** of the original (Resolve shows it as a compound clip in the pool), game sound muted;
- marks each play's beat.

Measured on Resolve Studio 21.1 (synthetic 4K test pattern vs vcam's ffmpeg render of the same shot list): framing within 0 px when the camera holds, ~half a frame of timing during moves; the freeze holds still; imported clips link and render.

## Steps
1. **Write the timelines:** `python3 $S/timeline_export.py` → one `<game>/tmp/timelines/<deliv>_<aspect>.fcpxml` per aspect (scratch), and `deliv.timelines.<aspect>` (name, items, total_s). It refuses an aspect that needs framing but has no shot list (→ hr-direct).
2. **Import each** with `timeline` → `import_timeline_checked` {path, `import_source_clips: true`, `require_temp_path: false`, `timeline_name`: the name printed}. Rules (all measured):
   - `import_source_clips` MUST be true. With false, every item comes in offline — even Resolve's own exported FCPXML of the same files. With true, a clip already in the pool is reused, not duplicated.
   - The name must not exist yet (Resolve returns nothing for a repeat). For a re-run, add " v2", " v3"… (`timeline_export.py --out` with an edited file, or rename the old timeline first); never delete an old timeline.
   - Expect `media.linked == media.total`. Anything offline: check the drive is mounted and the path in `media.clips` is current.
3. **Tidy and colour:** move the timeline to `_SEQUENCES` and the imported source clips to `FOOTAGE` (`media_pool` → `move_clips`). Every source clip whose encoding differs from the project input gets its own "Input Color Space" (`media_pool_item` → `set_clip_property`) from `media.clips.<clip>.encoding` → cameras.py ENCODINGS; read it back. The freeze compound inherits its clip's setting.
4. **Timeline settings:** `timeline` → `set_setting` useCustomSettings=1 and timelineResolutionWidth/Height from the aspect (9:16 1080×1920, 1:1 1080×1080, 4:5 1080×1350, 16:9 1920×1080) if the import didn't set them; read back resolution and timelineFrameRate (29.97).
5. **Blend the cuts between plays:** `timeline_item` → `add_transition` on each play except the last, `options` {"type": "Cross Dissolve", "category": "simple", "position": "end", "alignment": "center", "duration": 6} (0.2s). The originals supply the handle frames, and the shot lists' 0.2s handles keep the framing right through the dissolve. The teaser's freeze hard-cuts into the first play (no dissolve there). Transitions count in `item_index`, so add them from the last cut backwards; read back with `timeline` → `get_items` (kind "transition"). Viewers called straight cuts between plays "choppy".
6. **Brand bumpers** (if the brand has intro/outro clips): import them into `BRAND` and place them first/last.
7. **Check:** `timeline` → `source_range_report`: no gaps, source ranges = the `select` windows, length = `deliv.timelines.<aspect>.total_s` (+ bumpers) ± 0.5s. Capture one frame mid-play per play (`timeline_frame capture`, max_width 270) and compare with the hr-direct contact sheets — same framing.
8. **Write results:** `hrstate.py deliv merge resolve file.json` with `{"timelines": {"9:16": "..."}, "items": {"9:16": [{"item_id": "...", "clip": "...", "role": "play|teaser|freeze", "record_frame": 0, "frames": 75}]}}`. Then `hrstate.py deliv done assemble "<aspects, total s>"`.

Mixed sources: 59.94/29.97 conform cleanly; 24/25 fps clips judder on 29.97, so prefer another angle or accept it and note it in `flags`.

## Goals video of a reviewed game
Steps 2-5 and 7 also apply to the two files from `goals_timeline.py` (add `--parts` / `--framing` when used). Put no dissolve before a piece whose marker ends in " +": it continues the same goal.

**Vertical framing** (`--framing`; never assume the action is centred). In this order:
1. The player making the play is in frame, and so is the ball as it is shot. The scorer's WHOLE body (feet and arms too) is inside, with about 6% of the width to spare, from half a second before contact until the foot has gone through the ball.
2. Stay with the ball until it is seen in the net, plus about half a second.
3. Go back to the scorer and hold about 2 seconds: a brief celebration, then the next goal.

Start a goal only where the camera has found the play, even if that cuts part of the build-up.

Pick the points from frames of the small copies: one per second, five per second from the last pass to the net. Use as few as pass (aim for 12 or fewer per goal), because the person adjusts these keyframes by hand. Look at EVERY frame from half a second before contact until the ball is in the net: frames a second apart miss a scorer cut off at the edge. Also check test crops at the last pass, the shot, the ball in the net and the scorer afterwards. List every moment where player and ball can't both fit.

**Softer screams near the camera:** `python3 $S/soften.py <the goals' original clips> --out <reel folder>/sound` writes a full-length `_soft.wav` per clip and lists each scream it lowered. On both timelines, put each WAV on audio track 2 ("Softened") at the same source range and position as its clip, link it to that clip, and disable audio track 1 ("Original"). Switching the two tracks brings the original back. Compare the levels before and after around each goal and celebration, and list what was treated and what still stands out ("still stands out" = it overlaps too much to separate). A person has to judge it by ear.

**Check the shape last, on both timelines.** A timeline without its own settings follows the project, so building the vertical can turn the wide one vertical. Give each timeline `useCustomSettings=1` and its own size before building the other. As the very last step, after every other change, read back both sizes AND export a real frame of every goal from both: the wide must be 1920x1080 and the vertical 1080x1920, each filled, with no bars. An earlier check doesn't count once the project has been touched again.

**The person's own grade.** The project is colour managed (hr-project step 2), so a saved grade that brings its own colour space transforms converts twice and comes out far too bright. Its first (camera to working space) and last (working space to Rec.709) nodes must be off; nodes between them keep working if they expect DaVinci Wide Gamut/Intermediate. A film-look LUT placed after the last transform needs that transform: then set the project AND both timelines to plain DaVinci YRGB instead, and solve exposure again. Never edit the person's nodes without a yes. When their grade is done on one shape, put the other shape's clips in the same colour group, copy clip-level nodes, and compare frames.

**Start on the play, with a cover instead of an intro.** Videos open straight on the first shot. Each video gets one cover picture in two shapes, 1280x720 for the YouTube thumbnail and 1080x1920 for the Instagram cover: a real frame of the play or the celebration, the player's number, the kind of play and both logos. Pick the sharpest frame from the original clip. Ordinary sharpening and a softer background are fine; never use AI upscaling or change a face. On the vertical one keep everything that matters between y=240 and y=1680, which is what the profile grid shows. Show both covers and get a yes before exporting the videos.
- Draw it: `python3 $S/cover.py --picture <still.png> --wide <left,top,width> --vertical <left,top,width> --ours <club> --theirs <club> --play Goal --name "<full name>" --number <n> --date <YYYY-MM-DD> --out <reel folder>/cover`. For a team video use `--team "<club>" --group <age group>` in place of the name and number, and `--play` for the kind of post (Goals, Big saves), so a game's posts look like a set. LOOK at every cover, also at about 300 pixels wide.
- Add `--score 7-0` (ours first, marked FINAL) only when the person has given the score. Without it the cover says VS.
- If sunlit faces or white shirts are blown out, recover them from the original clip on a temporary timeline first; sharpening can't bring them back. Prefer a moment where no other child's face dominates.

**Opening card, only when the person asks for an intro.** It shows both teams' logos, the player's number and full name (left out on a team video), the kind of play and the date. Never add a score unless the person gives it. Take the names and date from the game's setup.
- Logos: `~/.hr_work/library/logos/<club>/logo.png` (or `.svg`, clear background), with a note of where each came from. Look there before searching a new opponent's own site. Don't recolour or redraw one.
- Draw it: `python3 $S/intro.py --ours <club> --theirs <club> --play Goal --name "<full name>" --number <n> --date <YYYY-MM-DD> --out <reel folder>/intro`. Leave out `--name` and `--number` for a team video. LOOK at both pictures before using them.
- The card has no photo unless the person asks for one. With the player's photo beside the title: add `--photo <cutout.png>`. Use a sharp photo the person supplied, from about the hips up, with the background cut out on this computer (on a Mac, the built-in Vision framework does it) and nothing retouched. Keep the photo and cut-out in `~/.hr_work/library/players/<player>/`, never in the repo or an online service. Check the hair edges.
- Add it to a COPY of the timeline, never the person's own. The first shot starts when the card's hold ends (`--hold`: 2 seconds for YouTube, 1 for Instagram, where people scroll fast), picture and sound together. The card's `.mov` goes on a video track above, from the very start; its last 0.4 seconds fade to clear over the first shot. Set the card's input colour space to Rec.709 Gamma 2.4 and give it no grade.
- Check a test export: the card's blue and white match the `.png`, the shots after the card match the timeline without it frame for frame, sound is in step, and the shape is right.

**Leave one wide and one vertical timeline**, named `<title> wide` and `<title> vertical`, and open the project on the wide one. Before the first import, list the timelines that are already there. Note the ID of every one this run creates, including the `_archived` copies the tools make. When both final timelines pass step 7, delete this run's other timelines by ID. Never delete one that was there before, or one the person has opened to work on or changed: list it instead. In a later run, use " v2" and leave the older pair alone.

## Done when
For every aspect: all items linked to the original files, no gaps, order teaser → freeze → middle → finale, keyframed framing matching the direct check, a dissolve on every play-to-play cut, length within the target, resolution and fps read back correctly.

## Known gaps
- Keyframes are linear between keys; the follow path's curves need ~10 keys per second of camera movement. Fewer, eased keys (closer to hand keyframing) would be easier to edit.
- The teaser whip blur isn't reproduced in Resolve (hard cut out of the freeze).
- No music track yet. Clip audio is kept as-is (no levels/ducking); the ffmpeg path (`/hr-finish`) does music + loudness.
